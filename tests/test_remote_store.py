"""Tests for SqliteRemoteStore schema, FTS5 triggers, precomputed counts, retention, and Turso URL helper."""

from __future__ import annotations

import asyncio
from pathlib import Path

from aggregator.models import BoardConfig, CompanyRecord, JobSummary, MetadataDetail
from aggregator.parsers.normalize import hash_external_path
from aggregator.storage.sqlite_store import SqliteRemoteStore
from aggregator.storage.turso_store import _libsql_http_base


def test_libsql_url_normalization() -> None:
    assert _libsql_http_base("libsql://hirebase-user.turso.io/") == "https://hirebase-user.turso.io"
    assert _libsql_http_base("https://hirebase-user.turso.io") == "https://hirebase-user.turso.io"


def test_sqlite_remote_store_fts_counts_close_and_prune(tmp_path: Path) -> None:
    async def run() -> None:
        store = SqliteRemoteStore(tmp_path / "remote.db")
        await store.init_schema()
        co = CompanyRecord(id="co-1", canonical_name="Acme Corp", slug="acme-corp", domain="acme.com")
        b = BoardConfig(
            id="workday:acme:careers",
            company_id="co-1",
            company_name="Acme Corp",
            ats_type="workday",
            cluster_bucket="workday:wd1",
            host="acme.wd1.myworkdayjobs.com",
            tenant="acme",
            site_id="Careers",
            base_url="https://acme.wd1.myworkdayjobs.com/Careers",
        )
        await store.upsert_companies_and_boards([co], [b])
        j = JobSummary(
            id="job1",
            board_id=b.id,
            company_id=co.id,
            ats_type="workday",
            external_path="/job/Austin/Rust-Engineer_R1",
            path_hash=hash_external_path("/job/Austin/Rust-Engineer_R1"),
            title="Senior Rust Engineer",
            company_name="Acme Corp",
            external_req_id="R1",
            dedup_key="dk1",
            locations_text="Austin, TX",
            remote_type="remote",
            tags_text="senior software",
            sort_at="2026-12-24T10:00:00Z",
            first_seen_at="2026-12-24T10:00:00Z",
        )
        await store.upsert_new_jobs([j])
        await store.update_precomputed_counts({"co-1": 1}, total_open_delta=1, board_counts={b.id: 1})

        await store.update_job_metadata("job1", MetadataDetail(country_code="US", additional_locs=["Denver, CO"]))

        # Verify FTS5 hit + metadata update
        hits = store.conn.execute(
            "SELECT j.id, j.country_code FROM jobs_fts f JOIN jobs j ON j.rowid = f.rowid WHERE jobs_fts MATCH 'rust'"
        ).fetchall()
        assert len(hits) == 1 and hits[0]["country_code"] == "US"

        # Verify no last_seen_at or redirect_url columns exist
        cols = {r[1] for r in store.conn.execute("PRAGMA table_info(jobs)").fetchall()}
        assert "last_seen_at" not in cols
        assert "redirect_url" not in cols
        assert "is_bootstrap" in cols and "sort_at" in cols

        # Close and prune
        await store.close_jobs(["job1"], closed_at="2026-12-01T00:00:00Z")
        await store.update_precomputed_counts({"co-1": -1}, total_open_delta=-1)
        assert store.conn.execute("SELECT open_job_count FROM companies WHERE id='co-1'").fetchone()[0] == 0
        assert store.conn.execute("SELECT value_int FROM stats_cache WHERE metric_key='total_open_jobs'").fetchone()[0] == 0

        deleted = await store.prune_closed_jobs(older_than_iso="2026-12-10T00:00:00Z")
        assert deleted == 1
        assert store.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        await store.close()

    asyncio.run(run())
