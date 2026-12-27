"""End-to-end correctness tests for Head-Poll, full-page stop rule, 2-strike GC, and launch sorting."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from aggregator.connectors.base import ConnectorRegistry
from aggregator.connectors.workday import WorkdayConnector
from aggregator.models import BoardConfig, CompanyRecord
from aggregator.scheduler import ClusterRateLimiter
from aggregator.state.local_cache import LocalCacheStore
from aggregator.storage.sqlite_store import SqliteRemoteStore
from aggregator.workers import bootstrap_board, poll_single_board, run_gc_for_board


class _SeqTransport:
    def __init__(self, pages: dict[int, tuple[int, dict[str, str], str]], details: dict[str, str] | None = None) -> None:
        self.pages = pages
        self.details = details or {}
        self.offsets_called: list[int] = []
        self.detail_calls: list[str] = []

    async def post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> tuple[int, dict[str, str], str]:
        off = int(payload["offset"])
        self.offsets_called.append(off)
        return self.pages[off]

    async def get_text(self, url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], str]:
        self.detail_calls.append(url)
        if url in self.details:
            return 200, {}, self.details[url]
        return 404, {}, ""


async def _setup(tmp_path: Path) -> tuple[LocalCacheStore, SqliteRemoteStore, ConnectorRegistry, BoardConfig]:
    co = CompanyRecord(id="co:acme", canonical_name="Acme", slug="acme")
    board = BoardConfig(
        id="workday:acme:careers",
        company_id="co:acme",
        company_name="Acme",
        ats_type="workday",
        cluster_bucket="workday:wd1",
        host="acme.wd1.myworkdayjobs.com",
        tenant="acme",
        site_id="Careers",
        base_url="https://acme.wd1.myworkdayjobs.com/Careers",
        config={"cxs_url": "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/Careers/jobs"},
    )
    cache = LocalCacheStore(tmp_path / "cache.db")
    cache.seed_boards([board], initial_poll_at=0.0)
    remote = SqliteRemoteStore(tmp_path / "remote.db")
    await remote.init_schema()
    await remote.upsert_companies_and_boards([co], [board])
    reg = ConnectorRegistry()
    reg.register(WorkdayConnector())
    return cache, remote, reg, board


def _item(i: int, posted: str = "Posted 30+ Days Ago") -> dict[str, Any]:
    return {"title": f"Role {i}", "externalPath": f"/job/HQ/Role_{i}", "locationsText": "NYC", "postedOn": posted, "bulletFields": [f"R{i}"]}


def test_head_poll_avoids_false_new_and_continues_past_pinned_known_job(tmp_path: Path) -> None:
    async def run() -> None:
        cache, remote, reg, board = await _setup(tmp_path)
        limiter = ClusterRateLimiter({"workday:wd1": 100.0})

        # Bootstrap 25 jobs (job 0..24)
        boot_tr = _SeqTransport(
            {
                0: (200, {}, json.dumps({"total": 25, "jobPostings": [_item(i) for i in range(20)]})),
                20: (200, {}, json.dumps({"total": 25, "jobPostings": [_item(i) for i in range(20, 25)]})),
            }
        )
        res_b = await bootstrap_board(board, reg, boot_tr, cache, remote, limiter)
        assert res_b["jobs"] == 25
        # Bootstrap must NOT make detail GET calls
        assert boot_tr.detail_calls == []
        assert remote.conn.execute("SELECT COUNT(*) FROM jobs WHERE is_bootstrap = 1").fetchone()[0] == 25

        # Top-20 eviction: job 0 disappears, job 20 shifts into page 0 -> MUST NOT look "new"!
        shifted_page0 = [_item(i) for i in range(1, 21)]
        shift_tr = _SeqTransport({0: (200, {}, json.dumps({"total": 24, "jobPostings": shifted_page0}))})
        st = cache.list_all_boards()[0]
        res_shift = await poll_single_board(st, reg, shift_tr, cache, remote, limiter, enrich_metadata=False)
        assert res_shift["new_jobs"] == 0
        assert shift_tr.offsets_called == [0]  # full page known -> stop immediately

        # Pinned/reposted known job 1 sits ABOVE brand-new job 99 -> MUST NOT stop at job 1!
        pinned_page0 = [_item(1)] + [_item(99, posted="Posted Today")] + [_item(i) for i in range(2, 20)]
        pinned_page1 = [_item(i) for i in range(20, 25)]
        det_url = "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/Careers/job/HQ/Role_99"
        pin_tr = _SeqTransport(
            {
                0: (200, {}, json.dumps({"total": 25, "jobPostings": pinned_page0})),
                20: (200, {}, json.dumps({"total": 25, "jobPostings": pinned_page1})),
            },
            details={
                det_url: json.dumps(
                    {
                        "jobPostingInfo": {
                            "jobDescription": "discard me",
                            "jobRequisitionLocation": {"country": {"alpha2Code": "US"}},
                            "additionalLocations": ["Boston"],
                        }
                    }
                )
            },
        )
        st2 = cache.list_all_boards()[0]
        res_pin = await poll_single_board(st2, reg, pin_tr, cache, remote, limiter, enrich_metadata=True)
        assert res_pin["new_jobs"] == 1
        assert pin_tr.offsets_called == [0, 20]
        assert len(pin_tr.detail_calls) == 1
        row99 = remote.conn.execute("SELECT is_bootstrap, country_code, sort_at FROM jobs WHERE external_path='/job/HQ/Role_99'").fetchone()
        assert row99["is_bootstrap"] == 0
        assert row99["country_code"] == "US"
        # Live discovery must sort strictly ahead of stale bootstrap jobs
        top = remote.conn.execute("SELECT external_path FROM jobs ORDER BY sort_at DESC, id DESC LIMIT 1").fetchone()[0]
        assert top == "/job/HQ/Role_99"

        cache.close()
        await remote.close()

    asyncio.run(run())


def test_gc_two_strike_closure_and_unseen_insert(tmp_path: Path) -> None:
    async def run() -> None:
        cache, remote, reg, board = await _setup(tmp_path)
        limiter = ClusterRateLimiter({"workday:wd1": 100.0})

        boot_tr = _SeqTransport(
            {
                0: (200, {}, json.dumps({"total": 21, "jobPostings": [_item(i) for i in range(20)]})),
                20: (200, {}, json.dumps({"total": 21, "jobPostings": [_item(20)]})),
            }
        )
        await bootstrap_board(board, reg, boot_tr, cache, remote, limiter)

        # GC sweep misses Role_20 and unexpectedly spots unseen Role_200
        gc_items = [_item(i) for i in range(20)] + [_item(200, posted="Posted Today")]
        gc_tr_1 = _SeqTransport(
            {
                0: (200, {}, json.dumps({"total": 21, "jobPostings": gc_items[:20]})),
                20: (200, {}, json.dumps({"total": 21, "jobPostings": gc_items[20:]})),
            }
        )
        st = cache.list_all_boards()[0]
        r1 = await run_gc_for_board(st, reg, gc_tr_1, cache, remote, limiter, enrich_metadata=False)
        assert r1["new_jobs"] == 1
        assert r1["closed_jobs"] == 0  # Strike 1 only

        # Strike 2 closes Role_20 cleanly
        r2 = await run_gc_for_board(st, reg, gc_tr_1, cache, remote, limiter, enrich_metadata=False)
        assert r2["new_jobs"] == 0
        assert r2["closed_jobs"] == 1
        assert remote.conn.execute("SELECT is_active FROM jobs WHERE external_path='/job/HQ/Role_20'").fetchone()[0] == 0
        assert remote.conn.execute("SELECT is_active FROM jobs WHERE external_path='/job/HQ/Role_200'").fetchone()[0] == 1

        # Maintenance 303 aborts GC without closing anything else
        gc_maint = _SeqTransport({0: (303, {"Location": "https://community.workday.com/maintenance-page"}, "")})
        rm = await run_gc_for_board(st, reg, gc_maint, cache, remote, limiter, enrich_metadata=False)
        assert rm["status"] == "maintenance"
        assert rm["closed_jobs"] == 0

        cache.close()
        await remote.close()

    asyncio.run(run())


def test_post_cap_fast_forward_skips_backlog_without_polluting_gc(tmp_path: Path) -> None:
    async def run() -> None:
        cache, remote, reg, board = await _setup(tmp_path)
        limiter = ClusterRateLimiter({"workday:wd1": 100.0})

        # Bootstrap 20 jobs
        boot_tr = _SeqTransport({0: (200, {}, json.dumps({"total": 20, "jobPostings": [_item(i) for i in range(20)]}))})
        await bootstrap_board(board, reg, boot_tr, cache, remote, limiter)
        assert remote.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 20

        # Simulate monthly cap pause + rollover to new month
        cache.set_paused_month("2026-12")
        assert cache.get_paused_month() == "2026-12"
        assert cache.record_monthly_writes("2026-12", 9_200_000) == 9_200_000
        cache.mark_all_boards_fast_forward()
        cache.clear_paused_month()
        assert cache.board_needs_fast_forward(board.id) is True

        # Board posted Role_900 during pause; fast-forward absorbs it locally (0 remote writes, 0 detail GETs)
        ff_page = [_item(900, posted="Posted 5 Days Ago")] + [_item(i) for i in range(1, 20)]
        ff_tr = _SeqTransport({0: (200, {}, json.dumps({"total": 20, "jobPostings": ff_page}))})
        st = cache.list_all_boards()[0]
        res_ff = await poll_single_board(st, reg, ff_tr, cache, remote, limiter, enrich_metadata=True)
        assert res_ff["status"] == "fast_forwarded"
        assert res_ff["new_jobs"] == 0
        assert res_ff["skipped_backlog"] == 1
        assert ff_tr.detail_calls == []
        assert cache.board_needs_fast_forward(board.id) is False
        assert remote.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 20

        # Later Role_900 vanishes for 2 consecutive sweeps -> must NOT close/decrement remote count!
        after_page = [_item(i) for i in range(1, 21)]
        after_tr = _SeqTransport({0: (200, {}, json.dumps({"total": 20, "jobPostings": after_page}))})
        # Role_20 is new now (normal post-reset live job) while Role_900 is gone
        await poll_single_board(st, reg, after_tr, cache, remote, limiter, enrich_metadata=False)
        res_after2 = await poll_single_board(st, reg, after_tr, cache, remote, limiter, enrich_metadata=False)
        # Only bootstrapped Role_0 (genuinely in remote) should close — skipped Role_900 must NOT inflate closed_jobs!
        assert res_after2["closed_jobs"] == 1
        assert remote.conn.execute("SELECT is_active FROM jobs WHERE external_path='/job/HQ/Role_0'").fetchone()[0] == 0
        # Remote has original 20 + genuinely new Role_20 (Role_900 was never written)
        assert remote.conn.execute("SELECT COUNT(*) FROM jobs WHERE external_path='/job/HQ/Role_900'").fetchone()[0] == 0
        assert remote.conn.execute("SELECT COUNT(*) FROM jobs WHERE external_path='/job/HQ/Role_20'").fetchone()[0] == 1

        cache.close()
        await remote.close()

    asyncio.run(run())
