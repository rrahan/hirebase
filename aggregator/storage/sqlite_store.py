"""Local SQLite RemoteStore implementation for offline testing and dev smoke runs."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path

from aggregator.models import BoardConfig, CompanyRecord, JobSummary, MetadataDetail
from aggregator.parsers.normalize import utc_now_iso
from aggregator.storage.base import QuotaTracker, load_schema_sql


class SqliteRemoteStore:
    """SQLite/FTS5 backend matching the exact schema deployed to Turso."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self.quota = QuotaTracker()

    async def init_schema(self) -> None:
        self.conn.executescript(load_schema_sql())
        now = utc_now_iso()
        with self.conn:
            for key in ("total_open_jobs", "total_active_boards", "total_companies"):
                self.conn.execute(
                    "INSERT OR IGNORE INTO stats_cache (metric_key, value_int, updated_at) VALUES (?, 0, ?)",
                    (key, now),
                )

    async def upsert_companies_and_boards(
        self,
        companies: Sequence[CompanyRecord],
        boards: Sequence[BoardConfig],
    ) -> None:
        now = utc_now_iso()
        with self.conn:
            for co in companies:
                self.conn.execute(
                    """
                    INSERT INTO companies (id, canonical_name, domain, slug, logo_url, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        canonical_name = excluded.canonical_name,
                        domain = COALESCE(excluded.domain, companies.domain),
                        logo_url = COALESCE(excluded.logo_url, companies.logo_url)
                    """,
                    (co.id, co.canonical_name, co.domain, co.slug, co.logo_url, now),
                )
            for b in boards:
                self.conn.execute(
                    """
                    INSERT INTO boards (id, company_id, ats_type, cluster_bucket, host, tenant, site_id, base_url, config_json, last_job_count)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        company_id = excluded.company_id,
                        cluster_bucket = excluded.cluster_bucket,
                        host = excluded.host,
                        base_url = excluded.base_url,
                        config_json = excluded.config_json
                    """,
                    (
                        b.id,
                        b.company_id,
                        b.ats_type,
                        b.cluster_bucket,
                        b.host,
                        b.tenant,
                        b.site_id,
                        b.base_url,
                        json.dumps(b.config),
                        b.job_count_hint,
                    ),
                )
            self.conn.execute(
                "INSERT INTO stats_cache (metric_key, value_int, updated_at) VALUES ('total_active_boards', ?, ?) "
                "ON CONFLICT(metric_key) DO UPDATE SET value_int = excluded.value_int, updated_at = excluded.updated_at",
                (len(boards), now),
            )
            self.conn.execute(
                "INSERT INTO stats_cache (metric_key, value_int, updated_at) VALUES ('total_companies', ?, ?) "
                "ON CONFLICT(metric_key) DO UPDATE SET value_int = excluded.value_int, updated_at = excluded.updated_at",
                (len(companies), now),
            )
        self.quota.record(writes=len(companies) + len(boards) + 2)

    async def upsert_new_jobs(self, jobs: Sequence[JobSummary]) -> int:
        if not jobs:
            return 0
        with self.conn:
            self.conn.executemany(
                """
                INSERT INTO jobs (
                    id, board_id, company_id, ats_type, external_path, external_req_id, dedup_key,
                    title, company_name, locations_text, additional_locs, country_code,
                    remote_type, time_type, tags_text, posted_label, posted_approx_at,
                    is_bootstrap, sort_at, is_active, first_seen_at, closed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, NULL)
                ON CONFLICT(board_id, external_path) DO UPDATE SET
                    is_active = 1,
                    closed_at = NULL,
                    title = excluded.title,
                    locations_text = COALESCE(excluded.locations_text, jobs.locations_text),
                    country_code = COALESCE(excluded.country_code, jobs.country_code),
                    additional_locs = COALESCE(excluded.additional_locs, jobs.additional_locs),
                    remote_type = CASE WHEN excluded.remote_type != 'unknown' THEN excluded.remote_type ELSE jobs.remote_type END,
                    time_type = COALESCE(excluded.time_type, jobs.time_type),
                    tags_text = excluded.tags_text
                WHERE jobs.is_active = 0
                   OR jobs.title != excluded.title
                   OR COALESCE(jobs.country_code, '') != COALESCE(excluded.country_code, jobs.country_code, '')
                   OR COALESCE(jobs.locations_text, '') != COALESCE(excluded.locations_text, jobs.locations_text, '')
                """,
                [
                    (
                        j.id,
                        j.board_id,
                        j.company_id,
                        j.ats_type,
                        j.external_path,
                        j.external_req_id,
                        j.dedup_key,
                        j.title,
                        j.company_name,
                        j.locations_text,
                        json.dumps(j.additional_locs) if j.additional_locs else None,
                        j.country_code,
                        j.remote_type,
                        j.time_type,
                        j.tags_text,
                        j.posted_label,
                        j.posted_approx_at,
                        1 if j.is_bootstrap else 0,
                        j.sort_at,
                        j.first_seen_at,
                    )
                    for j in jobs
                ],
            )
        self.quota.record(writes=len(jobs))
        return len(jobs)

    async def update_job_metadata(self, job_id: str, meta: MetadataDetail) -> None:
        with self.conn:
            self.conn.execute(
                """
                UPDATE jobs
                SET country_code = COALESCE(?, country_code),
                    additional_locs = COALESCE(?, additional_locs),
                    locations_text = COALESCE(?, locations_text),
                    remote_type = CASE WHEN ? IS NOT NULL AND ? != 'unknown' THEN ? ELSE remote_type END,
                    time_type = COALESCE(?, time_type),
                    posted_approx_at = COALESCE(?, posted_approx_at)
                WHERE id = ?
                """,
                (
                    meta.country_code,
                    json.dumps(meta.additional_locs) if meta.additional_locs else None,
                    meta.location_text,
                    meta.remote_type,
                    meta.remote_type,
                    meta.remote_type,
                    meta.time_type,
                    meta.start_date,
                    job_id,
                ),
            )
        self.quota.record(writes=1)

    async def close_jobs(self, job_ids: Sequence[str], *, closed_at: str) -> int:
        if not job_ids:
            return 0
        with self.conn:
            cur = self.conn.executemany(
                "UPDATE jobs SET is_active = 0, closed_at = ? WHERE id = ? AND is_active = 1",
                [(closed_at, jid) for jid in job_ids],
            )
        affected = cur.rowcount if cur.rowcount and cur.rowcount > 0 else len(job_ids)
        self.quota.record(writes=affected)
        return affected

    async def record_board_gc(self, board_id: str, *, last_job_count: int, gc_at: str) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE boards SET last_full_gc_at = ?, last_job_count = ?, last_polled_at = ? WHERE id = ?",
                (gc_at, last_job_count, gc_at, board_id),
            )
        self.quota.record(writes=1)

    async def update_precomputed_counts(
        self,
        company_deltas: dict[str, int],
        *,
        total_open_delta: int,
        board_counts: dict[str, int] | None = None,
    ) -> None:
        now = utc_now_iso()
        with self.conn:
            for cid, delta in company_deltas.items():
                if delta != 0:
                    self.conn.execute(
                        "UPDATE companies SET open_job_count = MAX(0, open_job_count + ?) WHERE id = ?",
                        (delta, cid),
                    )
            if total_open_delta != 0:
                self.conn.execute(
                    """
                    INSERT INTO stats_cache (metric_key, value_int, updated_at)
                    VALUES ('total_open_jobs', MAX(0, ?), ?)
                    ON CONFLICT(metric_key) DO UPDATE SET
                        value_int = MAX(0, stats_cache.value_int + ?),
                        updated_at = excluded.updated_at
                    """,
                    (total_open_delta, now, total_open_delta),
                )
            if board_counts:
                self.conn.executemany(
                    "UPDATE boards SET last_job_count = ?, last_polled_at = ? WHERE id = ?",
                    [(cnt, now, bid) for bid, cnt in board_counts.items()],
                )
        self.quota.record(writes=len(company_deltas) + (1 if total_open_delta else 0) + len(board_counts or {}))

    async def prune_closed_jobs(self, *, older_than_iso: str) -> int:
        with self.conn:
            cur = self.conn.execute(
                "DELETE FROM jobs WHERE is_active = 0 AND closed_at IS NOT NULL AND closed_at < ?",
                (older_than_iso,),
            )
        deleted = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        self.quota.record(writes=deleted)
        return deleted

    async def close(self) -> None:
        self.conn.close()
