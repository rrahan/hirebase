"""Tests for LocalCacheStore: full known-hash tracking, 2-strike GC, cooldowns, and EWMA."""

from __future__ import annotations

from pathlib import Path

from aggregator.models import BoardConfig
from aggregator.parsers.normalize import hash_external_path
from aggregator.state.local_cache import LocalCacheStore


def _board(bid: str, cluster: str = "workday:wd1", hint: int = 50) -> BoardConfig:
    return BoardConfig(
        id=bid,
        company_id="co-1",
        company_name="Acme",
        ats_type="workday",
        cluster_bucket=cluster,
        host="acme.wd1.myworkdayjobs.com",
        tenant="acme",
        site_id=bid.split(":")[-1],
        base_url="https://acme.wd1.myworkdayjobs.com/Careers",
        job_count_hint=hint,
    )


def test_known_jobs_full_set_and_two_strike_gc(tmp_path: Path) -> None:
    with LocalCacheStore(tmp_path / "cache.db") as cache:
        b = _board("workday:acme:careers")
        cache.seed_boards([b])
        h1 = hash_external_path("/job/1")
        h2 = hash_external_path("/job/2")
        cache.add_known_jobs(b.id, [(h1, "j1"), (h2, "j2")])

        assert cache.get_known_hashes(b.id) == {h1, h2}

        # First clean GC misses h2 -> miss_count=1, NOT closed yet
        closed_1 = cache.apply_clean_gc_sweep(b.id, {h1}, miss_threshold=2, now=1000.0)
        assert closed_1 == []
        assert cache.get_stats()["jobs_with_pending_miss"] == 1

        # If h2 reappears on next sweep, miss_count resets to 0
        closed_reset = cache.apply_clean_gc_sweep(b.id, {h1, h2}, miss_threshold=2, now=2000.0)
        assert closed_reset == []
        assert cache.get_stats()["jobs_with_pending_miss"] == 0

        # Two consecutive misses close h2 and remove it from known_jobs
        assert cache.apply_clean_gc_sweep(b.id, {h1}, miss_threshold=2, now=3000.0) == []
        assert cache.apply_clean_gc_sweep(b.id, {h1}, miss_threshold=2, now=4000.0) == ["j2"]
        assert cache.get_known_hashes(b.id) == {h1}


def test_cluster_cooldown_and_ewma_update(tmp_path: Path) -> None:
    with LocalCacheStore(tmp_path / "cache.db") as cache:
        b1 = _board("workday:acme:s1", cluster="workday:wd1")
        b2 = _board("workday:acme:s2", cluster="workday:wd5")
        cache.seed_boards([b1, b2], initial_poll_at=100.0)

        until = cache.set_cluster_cooldown("workday:wd1", base_seconds=30.0, now=200.0)
        assert until == 230.0
        due = cache.list_due_boards(now=210.0)
        assert [d.board.id for d in due] == [b2.id]

        cache.clear_cluster_cooldown("workday:wd1")
        due2 = cache.list_due_boards(now=210.0)
        assert {d.board.id for d in due2} == {b1.id, b2.id}

        cache.update_board_after_poll(b1.id, new_jobs_count=0, reported_total=50, next_poll_at=500.0, now=1000.0)
        ewma = cache.update_board_after_poll(b1.id, new_jobs_count=2, reported_total=52, next_poll_at=1600.0, now=1000.0 + 43200.0)
        assert ewma > 0.0
