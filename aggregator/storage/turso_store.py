"""Turso (libSQL) HTTP v2 pipeline RemoteStore implementation with batched writes & quota tracking."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from typing import Any

import httpx

from aggregator.models import BoardConfig, CompanyRecord, JobSummary, MetadataDetail
from aggregator.parsers.normalize import utc_now_iso
from aggregator.storage.base import QuotaTracker, load_schema_sql


class TursoQuotaBlockedError(RuntimeError):
    """Raised when Turso rejects a query with a BLOCKED quota error."""


def _libsql_http_base(url: str) -> str:
    """Normalize libsql:// or https:// database URL into Turso HTTP pipeline base URL."""
    cleaned = url.strip().rstrip("/")
    if cleaned.startswith("libsql://"):
        return "https://" + cleaned[len("libsql://") :]
    if cleaned.startswith("wss://"):
        return "https://" + cleaned[len("wss://") :]
    return cleaned


def _arg(val: Any) -> dict[str, Any]:
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "integer", "value": "1" if val else "0"}
    if isinstance(val, int):
        return {"type": "integer", "value": str(val)}
    if isinstance(val, float):
        return {"type": "float", "value": val}
    return {"type": "text", "value": str(val)}


class TursoStore:
    """Batched HTTP v2 pipeline adapter for Turso (`libSQL`) without extra native deps."""

    def __init__(
        self,
        database_url: str | None = None,
        auth_token: str | None = None,
        *,
        batch_size: int = 100,
        timeout: float = 30.0,
    ) -> None:
        url = database_url or os.environ.get("TURSO_DATABASE_URL", "")
        token = auth_token or os.environ.get("TURSO_AUTH_TOKEN", "")
        if not url or not token:
            raise ValueError("TURSO_DATABASE_URL and TURSO_AUTH_TOKEN must be set for TursoStore")
        self.pipeline_url = f"{_libsql_http_base(url)}/v2/pipeline"
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        self.batch_size = max(1, min(batch_size, 250))
        self.client = httpx.AsyncClient(timeout=timeout)
        self.quota = QuotaTracker()

    async def _execute_batch(self, statements: Sequence[tuple[str, Sequence[Any]]]) -> list[dict[str, Any]]:
        """Execute parameterized SQL statements in pipelined chunks over Turso HTTP API."""
        results: list[dict[str, Any]] = []
        for i in range(0, len(statements), self.batch_size):
            chunk = statements[i : i + self.batch_size]
            requests_payload: list[dict[str, Any]] = [
                {
                    "type": "execute",
                    "stmt": {
                        "sql": sql,
                        "args": [_arg(a) for a in args],
                    },
                }
                for sql, args in chunk
            ]
            requests_payload.append({"type": "close"})

            resp = await self.client.post(self.pipeline_url, headers=self.headers, json={"requests": requests_payload})
            if resp.status_code == 403 and "blocked" in resp.text.lower():
                raise TursoQuotaBlockedError(f"Turso quota blocked (HTTP 403): {resp.text[:200]}")
            resp.raise_for_status()
            data = resp.json()
            for item in data.get("results", []):
                if item.get("type") == "error":
                    err_obj = item.get("error") or {}
                    err_text = str(err_obj)
                    if "blocked" in err_text.lower() or "quota" in err_text.lower():
                        raise TursoQuotaBlockedError(f"Turso quota blocked: {err_text}")
                    raise RuntimeError(f"Turso SQL error: {err_obj}")
                res = item.get("response", {}).get("result", {})
                if res:
                    results.append(res)
                    self.quota.record(
                        reads=int(res.get("rows_read", 0) or 0),
                        writes=int(res.get("rows_written", 0) or res.get("affected_row_count", 0) or 0),
                    )
        return results

    async def init_schema(self) -> None:
        raw_sql = load_schema_sql()
        # Split cleanly keeping CREATE TRIGGER ... END; blocks intact
        stmts: list[tuple[str, Sequence[Any]]] = []
        buffer: list[str] = []
        in_trigger = False
        for line in raw_sql.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("--"):
                continue
            upper = stripped.upper()
            if upper.startswith("CREATE TRIGGER"):
                in_trigger = True
            buffer.append(line)
            if in_trigger and upper.endswith("END;"):
                stmts.append(("\n".join(buffer), ()))
                buffer.clear()
                in_trigger = False
            elif not in_trigger and stripped.endswith(";"):
                stmts.append(("\n".join(buffer), ()))
                buffer.clear()

        now = utc_now_iso()
        for key in ("total_open_jobs", "total_active_boards", "total_companies"):
            stmts.append(
                ("INSERT OR IGNORE INTO stats_cache (metric_key, value_int, updated_at) VALUES (?, 0, ?);", (key, now))
            )
        await self._execute_batch(stmts)

    async def upsert_companies_and_boards(
        self,
        companies: Sequence[CompanyRecord],
        boards: Sequence[BoardConfig],
    ) -> None:
        now = utc_now_iso()
        stmts: list[tuple[str, Sequence[Any]]] = []
        for co in companies:
            stmts.append(
                (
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
            )
        for b in boards:
            stmts.append(
                (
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
                    (b.id, b.company_id, b.ats_type, b.cluster_bucket, b.host, b.tenant, b.site_id, b.base_url, json.dumps(b.config), b.job_count_hint),
                )
            )
        stmts.append(
            (
                "INSERT INTO stats_cache (metric_key, value_int, updated_at) VALUES ('total_active_boards', ?, ?) "
                "ON CONFLICT(metric_key) DO UPDATE SET value_int = excluded.value_int, updated_at = excluded.updated_at",
                (len(boards), now),
            )
        )
        stmts.append(
            (
                "INSERT INTO stats_cache (metric_key, value_int, updated_at) VALUES ('total_companies', ?, ?) "
                "ON CONFLICT(metric_key) DO UPDATE SET value_int = excluded.value_int, updated_at = excluded.updated_at",
                (len(companies), now),
            )
        )
        await self._execute_batch(stmts)

    async def upsert_new_jobs(self, jobs: Sequence[JobSummary]) -> int:
        if not jobs:
            return 0
        sql = """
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
        """
        stmts = [
            (
                sql,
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
                ),
            )
            for j in jobs
        ]
        await self._execute_batch(stmts)
        return len(jobs)

    async def update_job_metadata(self, job_id: str, meta: MetadataDetail) -> None:
        sql = """
            UPDATE jobs
            SET country_code = COALESCE(?, country_code),
                additional_locs = COALESCE(?, additional_locs),
                locations_text = COALESCE(?, locations_text),
                remote_type = CASE WHEN ? IS NOT NULL AND ? != 'unknown' THEN ? ELSE remote_type END,
                time_type = COALESCE(?, time_type),
                posted_approx_at = COALESCE(?, posted_approx_at)
            WHERE id = ?
        """
        await self._execute_batch(
            [
                (
                    sql,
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
            ]
        )

    async def close_jobs(self, job_ids: Sequence[str], *, closed_at: str) -> int:
        if not job_ids:
            return 0
        stmts = [
            ("UPDATE jobs SET is_active = 0, closed_at = ? WHERE id = ? AND is_active = 1", (closed_at, jid))
            for jid in job_ids
        ]
        res = await self._execute_batch(stmts)
        return sum(int(r.get("affected_row_count", 0) or 0) for r in res)

    async def record_board_gc(self, board_id: str, *, last_job_count: int, gc_at: str) -> None:
        await self._execute_batch(
            [
                (
                    "UPDATE boards SET last_full_gc_at = ?, last_job_count = ?, last_polled_at = ? WHERE id = ?",
                    (gc_at, last_job_count, gc_at, board_id),
                )
            ]
        )

    async def update_precomputed_counts(
        self,
        company_deltas: dict[str, int],
        *,
        total_open_delta: int,
        board_counts: dict[str, int] | None = None,
    ) -> None:
        now = utc_now_iso()
        stmts: list[tuple[str, Sequence[Any]]] = []
        for cid, delta in company_deltas.items():
            if delta != 0:
                stmts.append(
                    ("UPDATE companies SET open_job_count = MAX(0, open_job_count + ?) WHERE id = ?", (delta, cid))
                )
        if total_open_delta != 0:
            stmts.append(
                (
                    """
                    INSERT INTO stats_cache (metric_key, value_int, updated_at)
                    VALUES ('total_open_jobs', MAX(0, ?), ?)
                    ON CONFLICT(metric_key) DO UPDATE SET
                        value_int = MAX(0, stats_cache.value_int + ?),
                        updated_at = excluded.updated_at
                    """,
                    (total_open_delta, now, total_open_delta),
                )
            )
        if board_counts:
            for bid, cnt in board_counts.items():
                stmts.append(
                    ("UPDATE boards SET last_job_count = ?, last_polled_at = ? WHERE id = ?", (cnt, now, bid))
                )
        if stmts:
            await self._execute_batch(stmts)

    async def prune_closed_jobs(self, *, older_than_iso: str) -> int:
        res = await self._execute_batch(
            [
                (
                    "DELETE FROM jobs WHERE is_active = 0 AND closed_at IS NOT NULL AND closed_at < ?",
                    (older_than_iso,),
                )
            ]
        )
        return sum(int(r.get("affected_row_count", 0) or 0) for r in res)

    async def close(self) -> None:
        await self.client.aclose()
