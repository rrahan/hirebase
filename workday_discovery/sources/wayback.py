"""Layer 2: Sharded Wayback Machine CDX API discovery with resume checkpoints."""

from __future__ import annotations

import json
from collections.abc import Sequence
from urllib.parse import quote

import httpx

from workday_discovery.http_client import DEFAULT_USER_AGENT, KeyedRateLimiter, fetch_text_with_retry
from workday_discovery.models import DiscoveryCandidate
from workday_discovery.parser import parse_workday_url
from workday_discovery.storage import DiscoveryStore

WAYBACK_CDX_URL = "https://web.archive.org/cdx/search/cdx"

# Workday data center clusters + path-based myworkdaysite.com
DEFAULT_WAYBACK_SHARDS: tuple[str, ...] = (
    "wd1.myworkdayjobs.com",
    "wd2.myworkdayjobs.com",
    "wd3.myworkdayjobs.com",
    "wd5.myworkdayjobs.com",
    "wd10.myworkdayjobs.com",
    "wd12.myworkdayjobs.com",
    "wd102.myworkdayjobs.com",
    "wd103.myworkdayjobs.com",
    "wd104.myworkdayjobs.com",
    "wd105.myworkdayjobs.com",
    "wd107.myworkdayjobs.com",
    "wd108.myworkdayjobs.com",
    "wd115.myworkdayjobs.com",
    "wd116.myworkdayjobs.com",
    "wd501.myworkdayjobs.com",
    "wd502.myworkdayjobs.com",
    "wd503.myworkdayjobs.com",
    "wd504.myworkdayjobs.com",
    "myworkdaysite.com",
)


def parse_wayback_resume_response(raw_text: str) -> tuple[list[list[str]], str | None]:
    """Parse JSON CDX payload with optional trailing blank row + resumeKey token."""
    data = json.loads(raw_text)
    if not data:
        return [], None

    # Format with showResumeKey=true&output=json:
    # [["original","statuscode"], [...], ..., [], ["<resumeKey>"]]
    resume_key: str | None = None
    rows = data
    if len(rows) >= 2 and rows[-2] == [] and isinstance(rows[-1], list) and len(rows[-1]) == 1:
        resume_key = rows[-1][0]
        rows = rows[:-2]

    # Skip header row if present
    if rows and rows[0] == ["original", "statuscode"]:
        rows = rows[1:]
    return rows, resume_key


async def discover_wayback(
    store: DiscoveryStore,
    *,
    shards: Sequence[str] = DEFAULT_WAYBACK_SHARDS,
    from_year: int | None = 2023,
    batch_limit: int = 5000,
    max_batches_per_shard: int | None = None,
    min_interval: float = 1.25,
    include_nonprod: bool = False,
) -> dict[str, int]:
    """Query Wayback CDX sharded by pod with resumeKey checkpointing and strict pacing."""
    limiter = KeyedRateLimiter(min_interval)
    stats = {"shards_completed": 0, "batches_fetched": 0, "portals_inserted": 0, "portals_updated": 0, "errors": 0}

    async with httpx.AsyncClient(
        timeout=75.0,
        headers={"User-Agent": DEFAULT_USER_AGENT},
        follow_redirects=True,
    ) as client:
        for shard in shards:
            ckpt_key = f"wayback:{shard}:from={from_year or 'all'}"
            ckpt = store.get_checkpoint(ckpt_key) or {"completed": False, "resume_key": None, "batches": 0}
            if ckpt.get("completed"):
                stats["shards_completed"] += 1
                continue

            resume_key: str | None = ckpt.get("resume_key")
            batches_done = int(ckpt.get("batches", 0))

            while True:
                if max_batches_per_shard is not None and batches_done >= max_batches_per_shard:
                    break

                params = [
                    f"url={quote(shard, safe='')}",
                    "matchType=domain",
                    "output=json",
                    "fl=original,statuscode",
                    "collapse=urlkey",
                    "showResumeKey=true",
                    f"limit={batch_limit}",
                ]
                if from_year is not None:
                    params.append(f"from={from_year}")
                if resume_key:
                    params.append(f"resumeKey={quote(resume_key, safe='')}")

                query_url = f"{WAYBACK_CDX_URL}?{'&'.join(params)}"
                try:
                    resp = await fetch_text_with_retry(
                        client,
                        query_url,
                        limiter=limiter,
                        limit_key="wayback",
                        max_attempts=3,
                        base_backoff=3.0,
                    )
                except Exception:
                    stats["errors"] += 1
                    break
                if resp.status_code >= 400:
                    stats["errors"] += 1
                    break

                try:
                    rows, next_resume_key = parse_wayback_resume_response(resp.text)
                except ValueError:
                    stats["errors"] += 1
                    break
                candidates: list[DiscoveryCandidate] = []
                for row in rows:
                    if not row:
                        continue
                    portal = parse_workday_url(row[0], include_nonprod=include_nonprod)
                    if portal is not None:
                        candidates.append(DiscoveryCandidate(portal=portal, source=f"wayback:{shard}"))

                if candidates:
                    ins, upd = store.upsert_candidates(candidates)
                    stats["portals_inserted"] += ins
                    stats["portals_updated"] += upd

                batches_done += 1
                stats["batches_fetched"] += 1
                resume_key = next_resume_key
                completed = resume_key is None
                store.set_checkpoint(
                    ckpt_key,
                    {"completed": completed, "resume_key": resume_key, "batches": batches_done},
                )
                if completed:
                    stats["shards_completed"] += 1
                    break

    return stats
