"""Command-line interface for the Workday career site discovery pipeline."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from workday_discovery.models import ValidationStatus
from workday_discovery.sources.careers import discover_from_careers, load_domains_file
from workday_discovery.sources.common_crawl import (
    DEFAULT_CC_DOMAINS,
    discover_common_crawl,
    discover_common_crawl_host_graph,
)
from workday_discovery.sources.seeds import import_seeds_from_file, import_seeds_from_url
from workday_discovery.sources.wayback import DEFAULT_WAYBACK_SHARDS, discover_wayback
from workday_discovery.storage import DiscoveryStore
from workday_discovery.validator import EXTENDED_SITE_ID_GUESSES, DEFAULT_SITE_ID_GUESSES, probe_host_candidates, validate_portals

DEFAULT_DB_PATH = Path("data/workday.db")


def _print_json(payload: dict) -> None:
    print(json.dumps(payload, indent=2))


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser with discovery, validation, and export subcommands."""
    parser = argparse.ArgumentParser(
        prog="workday-discovery",
        description="Discover and validate Workday career portals across Common Crawl, Wayback, corporate sites, and seeds.",
    )
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB_PATH),
        help="Path to SQLite state database (default: data/workday.db)",
    )
    parser.add_argument(
        "--include-nonprod",
        action="store_true",
        help="Include impl-/dr-/sandbox non-production Workday environments",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    # Layer 1: Common Crawl
    cc = sub.add_parser("commoncrawl", help="Layer 1: Discover portals via Common Crawl CDX and optional Host Graph")
    cc.add_argument("--crawls", type=int, default=3, help="Number of latest Common Crawl snapshots to scan (default: 3)")
    cc.add_argument("--crawl-id", action="append", help="Specific crawl ID(s) e.g. CC-MAIN-2026-47 (repeatable)")
    cc.add_argument("--max-pages", type=int, default=None, help="Cap CDX pages per domain per crawl (useful for testing)")
    cc.add_argument("--concurrency", type=int, default=1, help="Concurrent CDX page requests (default: 1)")
    cc.add_argument("--min-interval", type=float, default=1.0, help="Seconds between CC CDX requests (default: 1.0)")
    cc.add_argument("--host-graph", action="store_true", help="Also scan Common Crawl Host Hyperlink Graph for host leads")
    cc.add_argument("--graph-release", default=None, help="Specific hyperlink graph release ID")
    cc.add_argument("--graph-releases", type=int, default=1, help="Number of spaced quarterly graph releases to scan (default: 1)")

    # Layer 2: Wayback Machine CDX
    wb = sub.add_parser("wayback", help="Layer 2: Discover portals via sharded Wayback Machine CDX API")
    wb.add_argument("--from-year", type=int, default=2023, help="Earliest capture year (default: 2023; 0 for all)")
    wb.add_argument("--shard", action="append", help="Specific host shard(s) e.g. wd5.myworkdayjobs.com (repeatable)")
    wb.add_argument("--batch-limit", type=int, default=5000, help="Rows per resumeKey batch (default: 5000)")
    wb.add_argument("--max-batches", type=int, default=None, help="Cap batches per shard")
    wb.add_argument("--min-interval", type=float, default=1.25, help="Seconds between Wayback requests (default: 1.25)")

    # Layer 3: Reverse-crawl company websites
    car = sub.add_parser("careers", help="Layer 3: Reverse-crawl company domains for Workday links & CNAMEs")
    car.add_argument("--domains-file", required=True, help="Path to .txt or .csv list of company domains")
    car.add_argument("--concurrency", type=int, default=20, help="Concurrent domain scans (default: 20)")
    car.add_argument("--timeout", type=float, default=10.0, help="HTTP timeout per page in seconds (default: 10)")
    car.add_argument("--check-cname", action="store_true", help="Probe jobs.<domain>/careers.<domain> DNS CNAMEs")
    car.add_argument("--rescan", action="store_true", help="Ignore prior domain scan checkpoint and scan all domains")

    # Layer 4: Seeds / open datasets
    sd = sub.add_parser("seeds", help="Layer 4: Import Workday URLs from local files or remote raw URLs")
    sd.add_argument("--file", action="append", default=[], help="Local .txt/.csv/.json/.md seed file (repeatable)")
    sd.add_argument("--url", action="append", default=[], help="Remote raw dataset URL (repeatable)")

    # Host candidate site_id prober
    hp = sub.add_parser("host-probe", help="Probe host-only leads (e.g. from Host Graph) for common site_ids")
    hp.add_argument("--limit", type=int, default=None, help="Maximum unprobed hosts to check")
    hp.add_argument("--concurrency", type=int, default=4, help="Concurrent host probes (default: 4)")
    hp.add_argument("--per-pod-delay", type=float, default=0.8, help="Minimum delay per pod in seconds (default: 0.8)")
    hp.add_argument(
        "--reprobe-unmatched",
        action="store_true",
        help="Probe unmatched hosts (including probed=1) with the extended site_id guess dictionary",
    )

    # Live CXS validator
    val = sub.add_parser("validate", help="Probe stored portals against live Workday CXS /jobs API")
    val.add_argument("--limit", type=int, default=None, help="Maximum portals to validate in this run")
    val.add_argument("--concurrency", type=int, default=6, help="Concurrent validation requests (default: 6)")
    val.add_argument("--per-pod-delay", type=float, default=0.6, help="Seconds between hits on same pod (default: 0.6)")
    val.add_argument(
        "--revalidate-all",
        action="store_true",
        help="Re-validate all portals including already active/invalid ones",
    )
    val.add_argument("--no-curl-cffi", action="store_true", help="Force httpx instead of curl_cffi")

    # Export & stats
    exp = sub.add_parser("export", help="Export portals to JSON, JSONL, or CSV")
    exp.add_argument("--out", required=True, help="Output file path")
    exp.add_argument("--format", choices=["json", "jsonl", "csv"], default="json", help="Export format (default: json)")
    exp.add_argument("--only-active", action="store_true", help="Export only live-verified active portals")

    mg = sub.add_parser("merge-db", help="Merge portals, host candidates, and checkpoints from another SQLite DB")
    mg.add_argument("--from-db", action="append", required=True, help="Source SQLite DB path to merge (repeatable)")

    sub.add_parser("stats", help="Show discovery & validation counts from SQLite store")

    # End-to-end orchestrator
    pipe = sub.add_parser("run-pipeline", help="Run configured discovery layers, validate, and export")
    pipe.add_argument("--crawls", type=int, default=2, help="Common Crawl snapshots to scan (default: 2)")
    pipe.add_argument("--cc-max-pages", type=int, default=None, help="Optional cap on CC pages per domain")
    pipe.add_argument("--skip-wayback", action="store_true", help="Skip Layer 2 Wayback CDX")
    pipe.add_argument("--wayback-max-batches", type=int, default=2, help="Max batches per Wayback shard (default: 2)")
    pipe.add_argument("--domains-file", default=None, help="Optional Layer 3 company domains file")
    pipe.add_argument("--seed-file", action="append", default=[], help="Optional Layer 4 seed file(s)")
    pipe.add_argument("--validate-limit", type=int, default=None, help="Cap live validations in this run")
    pipe.add_argument("--export-out", default="data/workday_portals.json", help="Output export path")
    pipe.add_argument("--only-active", action="store_true", help="Export only verified active portals")

    return parser


async def _dispatch(args: argparse.Namespace) -> dict:
    with DiscoveryStore(args.db) as store:
        cmd = args.command

        if cmd == "commoncrawl":
            res: dict = {}
            if args.crawls > 0 or args.crawl_id:
                res = await discover_common_crawl(
                    store,
                    num_crawls=args.crawls,
                    crawl_ids=args.crawl_id,
                    domains=DEFAULT_CC_DOMAINS,
                    max_pages_per_domain=args.max_pages,
                    concurrency=args.concurrency,
                    min_interval=args.min_interval,
                    include_nonprod=args.include_nonprod,
                )
            if args.host_graph:
                res["host_graph"] = await discover_common_crawl_host_graph(
                    store,
                    release_id=args.graph_release,
                    num_releases=args.graph_releases,
                    include_nonprod=args.include_nonprod,
                )
            return res

        if cmd == "wayback":
            from_year = None if args.from_year <= 0 else args.from_year
            return await discover_wayback(
                store,
                shards=tuple(args.shard) if args.shard else DEFAULT_WAYBACK_SHARDS,
                from_year=from_year,
                batch_limit=args.batch_limit,
                max_batches_per_shard=args.max_batches,
                min_interval=args.min_interval,
                include_nonprod=args.include_nonprod,
            )

        if cmd == "careers":
            domains = load_domains_file(args.domains_file)
            ckpt_key = None if args.rescan else f"careers:{Path(args.domains_file).name}"
            return await discover_from_careers(
                store,
                domains,
                concurrency=args.concurrency,
                timeout=args.timeout,
                check_cname=args.check_cname,
                include_nonprod=args.include_nonprod,
                checkpoint_key=ckpt_key,
            )

        if cmd == "seeds":
            if not args.file and not args.url:
                raise ValueError("Specify at least one --file or --url")
            out: dict[str, list[dict]] = {"files": [], "urls": []}
            for f in args.file:
                out["files"].append({"file": f, **import_seeds_from_file(store, f, include_nonprod=args.include_nonprod)})
            for u in args.url:
                out["urls"].append({"url": u, **(await import_seeds_from_url(store, u, include_nonprod=args.include_nonprod))})
            return out

        if cmd == "host-probe":
            templates = EXTENDED_SITE_ID_GUESSES if args.reprobe_unmatched else DEFAULT_SITE_ID_GUESSES
            return await probe_host_candidates(
                store,
                limit=args.limit,
                concurrency=args.concurrency,
                per_pod_delay=args.per_pod_delay,
                site_id_templates=templates,
                include_probed=args.reprobe_unmatched,
            )

        if cmd == "validate":
            statuses = (
                tuple(s.value for s in ValidationStatus)
                if args.revalidate_all
                else (
                    ValidationStatus.UNVERIFIED.value,
                    ValidationStatus.MAINTENANCE.value,
                    ValidationStatus.RATE_LIMITED.value,
                    ValidationStatus.ERROR.value,
                )
            )
            return await validate_portals(
                store,
                statuses=statuses,
                limit=args.limit,
                concurrency=args.concurrency,
                per_pod_delay=args.per_pod_delay,
                use_curl_cffi=not args.no_curl_cffi,
            )

        if cmd == "export":
            count = store.export_portals(args.out, fmt=args.format, only_active=args.only_active)
            return {"exported": count, "output": args.out, "format": args.format}

        if cmd == "merge-db":
            return {"merged": [{"from": p, **store.merge_from_db(p)} for p in args.from_db]}

        if cmd == "stats":
            return store.get_stats()

        if cmd == "run-pipeline":
            summary: dict[str, object] = {}
            summary["commoncrawl"] = await discover_common_crawl(
                store,
                num_crawls=args.crawls,
                max_pages_per_domain=args.cc_max_pages,
                include_nonprod=args.include_nonprod,
            )
            if not args.skip_wayback:
                summary["wayback"] = await discover_wayback(
                    store,
                    max_batches_per_shard=args.wayback_max_batches,
                    include_nonprod=args.include_nonprod,
                )
            if args.domains_file:
                domains = load_domains_file(args.domains_file)
                summary["careers"] = await discover_from_careers(
                    store,
                    domains,
                    include_nonprod=args.include_nonprod,
                )
            if args.seed_file:
                summary["seeds"] = [
                    import_seeds_from_file(store, sf, include_nonprod=args.include_nonprod)
                    for sf in args.seed_file
                ]
            summary["validate"] = await validate_portals(store, limit=args.validate_limit)
            fmt = Path(args.export_out).suffix.lstrip(".").lower() or "json"
            if fmt not in ("json", "jsonl", "csv"):
                fmt = "json"
            exported = store.export_portals(args.export_out, fmt=fmt, only_active=args.only_active)
            summary["export"] = {"exported": exported, "output": args.export_out}
            summary["stats"] = store.get_stats()
            return summary

    raise ValueError(f"Unknown command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(_dispatch(args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    _print_json(result)
    return 0
