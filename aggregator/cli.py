"""CLI for seeding boards, Day-1 bootstrap, continuous daemon, GC, pruning, and smoke tests."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

from datetime import UTC, datetime

from aggregator.connectors.base import ConnectorRegistry
from aggregator.connectors.workday import CurlHttpTransport, WorkdayConnector
from aggregator.models import BoardConfig, CompanyRecord
from aggregator.parsers.normalize import make_board_id, make_slug
from aggregator.scheduler import ClusterRateLimiter
from aggregator.state.local_cache import LocalCacheStore
from aggregator.storage.base import RemoteStore
from aggregator.storage.sqlite_store import SqliteRemoteStore
from aggregator.storage.turso_store import TursoQuotaBlockedError, TursoStore
from aggregator.workers import bootstrap_board, run_daemon_cycle, run_retention_prune

logger = logging.getLogger(__name__)


def build_default_registry() -> ConnectorRegistry:
    registry = ConnectorRegistry()
    registry.register(WorkdayConnector())
    return registry


def _open_remote_store(args: argparse.Namespace) -> RemoteStore:
    if args.remote == "turso":
        return TursoStore()
    return SqliteRemoteStore(args.remote_db)


def load_workday_boards(
    *,
    portals_json: Path | None,
    discovery_db: Path | None,
    limit: int | None = None,
) -> tuple[list[CompanyRecord], list[BoardConfig]]:
    """Load and deduplicate active Workday portals into canonical Company + Board records."""
    rows: list[dict[str, Any]] = []
    if portals_json is not None:
        rows = json.loads(portals_json.read_text(encoding="utf-8"))
    elif discovery_db is not None:
        with sqlite3.connect(str(discovery_db)) as conn:
            conn.row_factory = sqlite3.Row
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM portals WHERE validation_status = 'active'"
                ).fetchall()
            ]
    else:
        raise ValueError("Provide --portals-json or --discovery-db")

    ordered = sorted(
        rows,
        key=lambda r: (
            str(r["tenant"]).lower(),
            str(r["site_id"]).lower(),
            0 if r.get("portal_type") == "myworkdayjobs" else 1,
        ),
    )

    seen_boards: set[tuple[str, str]] = set()
    companies_by_id: dict[str, CompanyRecord] = {}
    used_slugs: set[str] = set()
    boards: list[BoardConfig] = []

    for r in ordered:
        tenant_l = str(r["tenant"]).lower()
        site_l = str(r["site_id"]).lower()
        bkey = (tenant_l, site_l)
        if bkey in seen_boards:
            continue
        seen_boards.add(bkey)

        company_id = f"co:{tenant_l}"
        if company_id not in companies_by_id:
            raw_name = (r.get("company_name") or "").strip() or str(r["tenant"]).replace("-", " ").title()
            base_slug = make_slug(raw_name if raw_name else tenant_l)
            slug = base_slug if base_slug not in used_slugs else f"{base_slug}-{make_slug(tenant_l)}"
            if slug in used_slugs:
                slug = f"{base_slug}-{len(used_slugs)}"
            used_slugs.add(slug)
            companies_by_id[company_id] = CompanyRecord(
                id=company_id,
                canonical_name=raw_name,
                slug=slug,
                domain=(r.get("company_domain") or "").strip() or None,
            )

        co = companies_by_id[company_id]
        pod = (r.get("pod") or "").strip().lower() or None
        cluster = f"workday:{pod or str(r['host']).lower()}"
        boards.append(
            BoardConfig(
                id=make_board_id("workday", str(r["tenant"]), str(r["site_id"])),
                company_id=company_id,
                company_name=co.canonical_name,
                company_domain=co.domain,
                ats_type="workday",
                cluster_bucket=cluster,
                host=str(r["host"]).lower(),
                tenant=str(r["tenant"]),
                site_id=str(r["site_id"]),
                base_url=str(r["base_url"]).rstrip("/"),
                config={"cxs_url": r["cxs_url"], "portal_type": r.get("portal_type", "myworkdayjobs")},
                job_count_hint=int(r.get("job_count") or 0),
            )
        )
        if limit is not None and len(boards) >= limit:
            break

    return list(companies_by_id.values()), boards


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hirebase-aggregator", description="Metadata-first multi-ATS job aggregator")
    parser.add_argument("--cache-db", type=Path, default=Path("data/local_cache.db"))
    parser.add_argument("--remote", choices=["sqlite", "turso"], default="sqlite")
    parser.add_argument("--remote-db", type=Path, default=Path("data/jobs_remote.db"))
    parser.add_argument("--log-level", default="INFO")

    sub = parser.add_subparsers(dest="command", required=True)

    sd = sub.add_parser("seed-boards", help="Seed deduplicated active Workday boards into cache + remote DB")
    sd.add_argument("--portals-json", type=Path, default=None)
    sd.add_argument("--discovery-db", type=Path, default=Path("data/workday.db"))
    sd.add_argument("--limit", type=int, default=None)

    bs = sub.add_parser("bootstrap", help="Initial full-board list POST sweep (0 detail GETs, is_bootstrap=1)")
    bs.add_argument("--limit", type=int, default=None, help="Cap number of boards to bootstrap")
    bs.add_argument("--concurrency", type=int, default=6)
    bs.add_argument("--wd1-rps", type=float, default=1.2)
    bs.add_argument("--force", action="store_true", help="Re-bootstrap boards already marked polled")

    dm = sub.add_parser("run-daemon", help="Run continuous 3-loop polling, GC, and retention daemon")
    dm.add_argument("--poll-limit", type=int, default=40)
    dm.add_argument("--gc-limit", type=int, default=4)
    dm.add_argument("--gc-hours", type=float, default=24.0)
    dm.add_argument("--retention-days", type=int, default=14)
    dm.add_argument("--sleep-seconds", type=float, default=5.0)
    dm.add_argument("--cycles", type=int, default=None, help="Optional cap on daemon iterations")
    dm.add_argument("--concurrency", type=int, default=6)
    dm.add_argument("--no-metadata-detail", action="store_true", help="Disable post-bootstrap metadata-only GET calls")
    dm.add_argument(
        "--max-monthly-writes",
        type=int,
        default=int(os.environ.get("MAX_MONTHLY_WRITES", "9200000")),
        help="Soft monthly write cap (0 disables). Pauses writes cleanly until next UTC month with no backlog carry-over.",
    )

    pr = sub.add_parser("prune", help="Hard-delete closed jobs older than retention window")
    pr.add_argument("--retention-days", type=int, default=14)

    sub.add_parser("stats", help="Print local cache statistics")
    return parser


async def _dispatch(args: argparse.Namespace) -> dict[str, Any]:
    cmd = args.command
    if cmd == "stats":
        with LocalCacheStore(args.cache_db) as cache:
            return cache.get_stats()

    remote = _open_remote_store(args)
    try:
        await remote.init_schema()
        if cmd == "seed-boards":
            companies, boards = load_workday_boards(
                portals_json=args.portals_json,
                discovery_db=None if args.portals_json else args.discovery_db,
                limit=args.limit,
            )
            with LocalCacheStore(args.cache_db) as cache:
                inserted = cache.seed_boards(boards)
            await remote.upsert_companies_and_boards(companies, boards)
            return {"companies": len(companies), "boards": len(boards), "cache_inserted": inserted}

        if cmd == "prune":
            deleted = await run_retention_prune(remote, retention_days=args.retention_days)
            return {"pruned_jobs": deleted, "quota": remote.quota.as_dict()}

        registry = build_default_registry()
        budgets = {
            "workday:wd1": getattr(args, "wd1_rps", float(os.environ.get("WD1_RPS", "1.2"))),
            "workday:wd3": float(os.environ.get("WD3_RPS", "1.2")),
            "workday:wd5": float(os.environ.get("WD5_RPS", "1.2")),
            "default": float(os.environ.get("DEFAULT_POD_RPS", "0.8")),
        }
        limiter = ClusterRateLimiter(budgets)

        with LocalCacheStore(args.cache_db) as cache:
            async with CurlHttpTransport(timeout=15.0) as transport:
                if cmd == "bootstrap":
                    all_targets = cache.list_all_boards()
                    targets = all_targets if args.force else [st for st in all_targets if not st.last_polled_at]
                    skipped = len(all_targets) - len(targets)
                    if args.limit is not None:
                        targets = targets[: args.limit]
                    sem = asyncio.Semaphore(args.concurrency)
                    totals = {"boards": 0, "ok": 0, "jobs": 0, "errors": 0, "skipped": skipped, "target_total": len(targets)}
                    if skipped:
                        print(f"Resuming bootstrap: skipping {skipped} already-polled boards, {len(targets)} remaining", flush=True)

                    async def _boot(st) -> None:
                        try:
                            async with sem:
                                res = await bootstrap_board(st.board, registry, transport, cache, remote, limiter)
                        except Exception as exc:
                            logger.warning("bootstrap error for %s: %s", st.board.id, exc)
                            res = {"status": "error", "jobs": 0}
                        totals["boards"] += 1
                        if res["status"] == "ok":
                            totals["ok"] += 1
                            totals["jobs"] += res["jobs"]
                        else:
                            totals["errors"] += 1
                        if totals["boards"] % 50 == 0 or totals["boards"] == totals["target_total"]:
                            print(
                                f"bootstrap progress: {totals['boards']}/{totals['target_total']} "
                                f"ok={totals['ok']} err={totals['errors']} jobs={totals['jobs']} "
                                f"writes={remote.quota.rows_written}",
                                flush=True,
                            )

                    await asyncio.gather(*(_boot(st) for st in targets))
                    if args.limit is None and totals["errors"] == 0:
                        cache.mark_bootstrap_complete()
                    return {**totals, "quota": remote.quota.as_dict()}

                if cmd == "run-daemon":
                    cycle = 0
                    prev_writes = remote.quota.rows_written
                    agg = {"cycles": 0, "boards_polled": 0, "gc_runs": 0, "new_jobs": 0, "closed_jobs": 0, "pruned": 0, "paused_cycles": 0}
                    while args.cycles is None or cycle < args.cycles:
                        month = datetime.now(UTC).strftime("%Y-%m")
                        paused_month = cache.get_paused_month()
                        if paused_month is not None:
                            if paused_month == month:
                                agg["paused_cycles"] += 1
                                logger.warning(
                                    "Monthly write cap active for %s (used=%d cap=%d); sleeping 900s to keep website live",
                                    month,
                                    cache.get_monthly_writes(month),
                                    args.max_monthly_writes,
                                )
                                cycle += 1
                                if args.cycles is None or cycle < args.cycles:
                                    await asyncio.sleep(900.0)
                                continue
                            # New UTC month rolled over: fast-forward all boards locally so no stale backlog carries over.
                            logger.warning(
                                "Month rolled over (%s -> %s): clearing pause and marking boards fast-forward (no backlog backfill)",
                                paused_month,
                                month,
                            )
                            cache.mark_all_boards_fast_forward()
                            cache.clear_paused_month()

                        used_before = cache.get_monthly_writes(month)
                        if args.max_monthly_writes > 0 and used_before >= args.max_monthly_writes:
                            cache.set_paused_month(month)
                            logger.warning(
                                "Reached MAX_MONTHLY_WRITES (%d >= %d) for %s; pausing writes until next month",
                                used_before,
                                args.max_monthly_writes,
                                month,
                            )
                            continue

                        try:
                            res = await run_daemon_cycle(
                                registry,
                                transport,
                                cache,
                                remote,
                                limiter,
                                poll_limit=args.poll_limit,
                                gc_limit=args.gc_limit,
                                gc_interval_s=args.gc_hours * 3600.0,
                                concurrency=args.concurrency,
                                enrich_metadata=not args.no_metadata_detail,
                            )
                            # Run retention prune once every ~12 hours of cycles (~500 cycles at 5s pause)
                            if (cycle + 1) % 500 == 0:
                                agg["pruned"] += await run_retention_prune(remote, retention_days=args.retention_days)
                        except TursoQuotaBlockedError as exc:
                            delta = remote.quota.rows_written - prev_writes
                            prev_writes = remote.quota.rows_written
                            cache.record_monthly_writes(month, delta)
                            cache.set_paused_month(month)
                            logger.warning("Turso BLOCKED quota hit (%s); pausing writes for %s without crash-looping", exc, month)
                            cycle += 1
                            if args.cycles is None or cycle < args.cycles:
                                await asyncio.sleep(900.0)
                            continue

                        delta = remote.quota.rows_written - prev_writes
                        prev_writes = remote.quota.rows_written
                        total_month = cache.record_monthly_writes(month, delta)
                        cycle += 1
                        agg["cycles"] = cycle
                        for k in ("boards_polled", "gc_runs", "new_jobs", "closed_jobs"):
                            agg[k] += int(res.get(k, 0))
                        if args.max_monthly_writes > 0 and total_month >= args.max_monthly_writes:
                            cache.set_paused_month(month)
                            logger.warning(
                                "Reached MAX_MONTHLY_WRITES (%d >= %d) for %s; pausing writes until next month",
                                total_month,
                                args.max_monthly_writes,
                                month,
                            )
                        if args.cycles is None or cycle < args.cycles:
                            await asyncio.sleep(args.sleep_seconds)
                    return {**agg, "quota": remote.quota.as_dict()}

        raise ValueError(f"Unknown command: {cmd}")
    finally:
        await remote.close()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO))
    try:
        result = asyncio.run(_dispatch(args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0
