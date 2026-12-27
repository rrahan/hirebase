"""3-Loop metadata-first aggregation engine: Head-Poll, Safe 2-Strike GC, and Retention Pruner."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from aggregator.connectors.base import ConnectorRegistry, HttpTransport
from aggregator.models import BoardConfig, JobSummary, PollStatus
from aggregator.parsers.normalize import utc_now_iso
from aggregator.scheduler import ClusterRateLimiter, compute_poll_interval_seconds
from aggregator.state.local_cache import BoardState, LocalCacheStore
from aggregator.storage.base import RemoteStore

logger = logging.getLogger(__name__)


def _apply_metadata(job: JobSummary, meta: Any) -> None:
    if meta is None:
        return
    if meta.country_code:
        job.country_code = meta.country_code
    if meta.additional_locs:
        job.additional_locs = meta.additional_locs
    if meta.location_text:
        job.locations_text = meta.location_text
    if meta.remote_type and meta.remote_type != "unknown":
        job.remote_type = meta.remote_type
    if meta.time_type:
        job.time_type = meta.time_type
    if meta.start_date:
        job.posted_approx_at = meta.start_date


async def bootstrap_board(
    board: BoardConfig,
    registry: ConnectorRegistry,
    transport: HttpTransport,
    cache: LocalCacheStore,
    remote: RemoteStore,
    limiter: ClusterRateLimiter,
) -> dict[str, Any]:
    """Bootstrap all jobs on one board (`is_bootstrap=1`, `sort_at=posted_approx_at`, 0 detail GETs)."""
    connector = registry.get(board.ats_type)
    bucket = connector.cluster_bucket(board)
    sweep = await connector.sweep_all_pages(
        board,
        transport,
        wait_fn=lambda b: limiter.wait(b, lane="head"),
        is_bootstrap=True,
    )
    if sweep.status in (PollStatus.RATE_LIMITED, PollStatus.MAINTENANCE):
        cache.set_cluster_cooldown(bucket)
        return {"board_id": board.id, "status": sweep.status.value, "jobs": 0}
    if sweep.status != PollStatus.OK:
        cache.record_board_error(board.id, backoff_seconds=3600.0)
        return {"board_id": board.id, "status": sweep.status.value, "jobs": 0}

    cache.clear_cluster_cooldown(bucket)
    if sweep.jobs:
        existing = cache.get_known_hashes(board.id)
        newly_added = sum(1 for j in sweep.jobs if j.path_hash not in existing)
        await remote.upsert_new_jobs(sweep.jobs)
        cache.add_known_jobs(board.id, [(j.path_hash, j.id) for j in sweep.jobs])
        if newly_added > 0:
            await remote.update_precomputed_counts(
                {board.company_id: newly_added},
                total_open_delta=newly_added,
                board_counts={board.id: len(sweep.jobs)},
            )
    else:
        await remote.record_board_gc(board.id, last_job_count=0, gc_at=utc_now_iso())

    reported = sweep.reported_total if sweep.reported_total is not None else len(sweep.jobs)
    interval = compute_poll_interval_seconds(0.0, reported)
    cache.update_board_after_poll(board.id, new_jobs_count=0, reported_total=reported, next_poll_at=time.time() + interval)
    return {"board_id": board.id, "status": "ok", "jobs": len(sweep.jobs), "pages": sweep.pages_fetched}


async def poll_single_board(
    state: BoardState,
    registry: ConnectorRegistry,
    transport: HttpTransport,
    cache: LocalCacheStore,
    remote: RemoteStore,
    limiter: ClusterRateLimiter,
    *,
    max_head_pages: int = 5,
    enrich_metadata: bool = True,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Loop 1: Poll newest pages until an entire page of jobs is already known locally."""
    board = state.board
    connector = registry.get(board.ats_type)
    bucket = connector.cluster_bucket(board)
    ts = time.time() if now_ts is None else now_ts

    known = cache.get_known_hashes(board.id)
    new_jobs_by_path: dict[bytes, JobSummary] = {}
    first_page_hashes: set[bytes] = set()
    reported_total: int | None = None
    offset = 0
    pages_fetched = 0
    clean_single_page_complete = False

    while pages_fetched < max_head_pages:
        await limiter.wait(bucket, lane="head")
        page = await connector.fetch_page(board, transport, offset=offset, is_bootstrap=False)
        pages_fetched += 1

        if page.status in (PollStatus.RATE_LIMITED, PollStatus.MAINTENANCE):
            cache.set_cluster_cooldown(bucket)
            return {"board_id": board.id, "status": page.status.value, "new_jobs": 0, "closed_jobs": 0}
        if page.status != PollStatus.OK:
            backoff = min(300.0 * (2 ** min(state.consecutive_errors, 5)), 86400.0)
            cache.record_board_error(board.id, backoff_seconds=backoff, now=ts)
            return {"board_id": board.id, "status": page.status.value, "new_jobs": 0, "closed_jobs": 0}

        if offset == 0:
            cache.clear_cluster_cooldown(bucket)
            reported_total = page.reported_total if page.reported_total is not None else len(page.jobs)
            first_page_hashes = {j.path_hash for j in page.jobs}
            if reported_total <= 20 and len(page.jobs) == reported_total:
                clean_single_page_complete = True

        if not page.jobs:
            break

        unseen_on_page = 0
        for job in page.jobs:
            if job.path_hash not in known and job.path_hash not in new_jobs_by_path:
                new_jobs_by_path[job.path_hash] = job
                unseen_on_page += 1

        # Correctness rule: NEVER stop at the first known job (a repost/pin may sit above new roles).
        # Stop only after a FULL page consists purely of already-known paths.
        if unseen_on_page == 0:
            break
        offset += 20
        if reported_total is not None and offset >= reported_total:
            break

    new_jobs = list(new_jobs_by_path.values())
    if cache.board_needs_fast_forward(board.id):
        # Post-cap month rollover: absorb paused-window postings locally so we never backfill
        # stale backlog into the new month's write quota.
        if new_jobs:
            cache.add_known_jobs(board.id, [(j.path_hash, j.id) for j in new_jobs], in_remote=False)
        cache.clear_board_fast_forward(board.id)
        total_now = reported_total if reported_total is not None else state.last_total
        interval = compute_poll_interval_seconds(state.ewma_posts_per_day, total_now, saw_new_jobs=False)
        cache.update_board_after_poll(board.id, new_jobs_count=0, reported_total=total_now, next_poll_at=ts + interval, now=ts)
        return {
            "board_id": board.id,
            "status": "fast_forwarded",
            "pages": pages_fetched,
            "new_jobs": 0,
            "closed_jobs": 0,
            "skipped_backlog": len(new_jobs),
        }

    if new_jobs and enrich_metadata and connector.supports_metadata_detail:
        for job in new_jobs:
            await limiter.wait(bucket, lane="bg")
            meta = await connector.fetch_metadata_detail(board, job, transport)
            _apply_metadata(job, meta)

    closed_ids: list[str] = []
    if new_jobs:
        await remote.upsert_new_jobs(new_jobs)
        cache.add_known_jobs(board.id, [(j.path_hash, j.id) for j in new_jobs])

    # Boards with <=20 jobs get full coverage in Loop 1, so apply 2-strike GC safely here.
    if clean_single_page_complete:
        present = first_page_hashes | {j.path_hash for j in new_jobs}
        closed_ids = cache.apply_clean_gc_sweep(board.id, present, miss_threshold=2, now=ts)
        if closed_ids:
            await remote.close_jobs(closed_ids, closed_at=utc_now_iso())

    delta = len(new_jobs) - len(closed_ids)
    total_now = reported_total if reported_total is not None else state.last_total
    if new_jobs or closed_ids:
        await remote.update_precomputed_counts(
            {board.company_id: delta} if delta != 0 else {},
            total_open_delta=delta,
            board_counts={board.id: total_now},
        )

    # Preview next EWMA interval cleanly using updated velocity
    temp_ewma = cache.update_board_after_poll(
        board.id,
        new_jobs_count=len(new_jobs),
        reported_total=total_now,
        next_poll_at=ts + compute_poll_interval_seconds(state.ewma_posts_per_day, total_now, saw_new_jobs=bool(new_jobs)),
        now=ts,
    )
    refined_interval = compute_poll_interval_seconds(temp_ewma, total_now, saw_new_jobs=bool(new_jobs))
    with cache.conn:
        cache.conn.execute("UPDATE board_state SET next_poll_at = ? WHERE board_id = ?", (ts + refined_interval, board.id))

    return {
        "board_id": board.id,
        "status": "ok",
        "pages": pages_fetched,
        "new_jobs": len(new_jobs),
        "closed_jobs": len(closed_ids),
    }


async def run_gc_for_board(
    state: BoardState,
    registry: ConnectorRegistry,
    transport: HttpTransport,
    cache: LocalCacheStore,
    remote: RemoteStore,
    limiter: ClusterRateLimiter,
    *,
    enrich_metadata: bool = True,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Loop 2: Full safe GC sweep; inserts any missed new jobs and closes only on 2 consecutive misses."""
    board = state.board
    connector = registry.get(board.ats_type)
    bucket = connector.cluster_bucket(board)
    ts = time.time() if now_ts is None else now_ts

    sweep = await connector.sweep_all_pages(
        board,
        transport,
        wait_fn=lambda b: limiter.wait(b, lane="bg"),
        is_bootstrap=False,
    )
    if sweep.status in (PollStatus.RATE_LIMITED, PollStatus.MAINTENANCE):
        cache.set_cluster_cooldown(bucket)
        return {"board_id": board.id, "status": sweep.status.value, "new_jobs": 0, "closed_jobs": 0}
    if not sweep.is_clean_for_gc:
        logger.info("Skipping GC mutation for %s (status=%s fetched=%d total=%s)", board.id, sweep.status.value, len(sweep.jobs), sweep.reported_total)
        return {"board_id": board.id, "status": "aborted_incomplete", "new_jobs": 0, "closed_jobs": 0}

    cache.clear_cluster_cooldown(bucket)
    known = cache.get_known_hashes(board.id)
    unseen = [j for j in sweep.jobs if j.path_hash not in known]

    if unseen:
        if cache.board_needs_fast_forward(board.id):
            cache.add_known_jobs(board.id, [(j.path_hash, j.id) for j in unseen], in_remote=False)
            cache.clear_board_fast_forward(board.id)
            unseen = []
        else:
            if enrich_metadata and connector.supports_metadata_detail:
                for job in unseen:
                    await limiter.wait(bucket, lane="bg")
                    meta = await connector.fetch_metadata_detail(board, job, transport)
                    _apply_metadata(job, meta)
            await remote.upsert_new_jobs(unseen)
            cache.add_known_jobs(board.id, [(j.path_hash, j.id) for j in unseen])

    present_hashes = {j.path_hash for j in sweep.jobs}
    closed_ids = cache.apply_clean_gc_sweep(board.id, present_hashes, miss_threshold=2, now=ts)
    if closed_ids:
        await remote.close_jobs(closed_ids, closed_at=utc_now_iso())

    delta = len(unseen) - len(closed_ids)
    total_now = sweep.reported_total if sweep.reported_total is not None else len(sweep.jobs)
    await remote.record_board_gc(board.id, last_job_count=total_now, gc_at=utc_now_iso())
    if delta != 0:
        await remote.update_precomputed_counts({board.company_id: delta}, total_open_delta=delta)

    return {
        "board_id": board.id,
        "status": "ok",
        "pages": sweep.pages_fetched,
        "new_jobs": len(unseen),
        "closed_jobs": len(closed_ids),
    }


async def run_retention_prune(remote: RemoteStore, *, retention_days: int = 14) -> int:
    """Loop 3: Hard-delete closed job rows older than retention window."""
    cutoff = (datetime.now(UTC) - timedelta(days=retention_days)).isoformat(timespec="seconds").replace("+00:00", "Z")
    return await remote.prune_closed_jobs(older_than_iso=cutoff)


async def run_daemon_cycle(
    registry: ConnectorRegistry,
    transport: HttpTransport,
    cache: LocalCacheStore,
    remote: RemoteStore,
    limiter: ClusterRateLimiter,
    *,
    poll_limit: int = 40,
    gc_limit: int = 4,
    gc_interval_s: float = 86400.0,
    concurrency: int = 6,
    enrich_metadata: bool = True,
) -> dict[str, Any]:
    """Execute one bounded cycle of Head-Poll + GC (used by continuous daemon & smoke tests)."""
    due = cache.list_due_boards(limit=poll_limit)
    gc_due = cache.list_boards_due_for_gc(older_than_s=gc_interval_s, limit=gc_limit)
    sem = asyncio.Semaphore(concurrency)
    summary: dict[str, Any] = defaultdict(int)

    async def _poll_one(st: BoardState) -> None:
        async with sem:
            res = await poll_single_board(st, registry, transport, cache, remote, limiter, enrich_metadata=enrich_metadata)
        summary["boards_polled"] += 1
        summary["new_jobs"] += res["new_jobs"]
        summary["closed_jobs"] += res["closed_jobs"]
        if res["status"] != "ok":
            summary["errors"] += 1

    async def _gc_one(st: BoardState) -> None:
        async with sem:
            res = await run_gc_for_board(st, registry, transport, cache, remote, limiter, enrich_metadata=enrich_metadata)
        summary["gc_runs"] += 1
        summary["new_jobs"] += res["new_jobs"]
        summary["closed_jobs"] += res["closed_jobs"]

    if due:
        await asyncio.gather(*(_poll_one(st) for st in due))
    if gc_due:
        await asyncio.gather(*(_gc_one(st) for st in gc_due))
    return dict(summary)
