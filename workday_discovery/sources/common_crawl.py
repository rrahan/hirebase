"""Layer 1: Common Crawl CDX index and Host Hyperlink Graph discovery."""

from __future__ import annotations

import asyncio
import json
import re
import zlib
from collections.abc import Sequence

import httpx

from workday_discovery.http_client import (
    DEFAULT_USER_AGENT,
    RETRYABLE_STATUS_CODES,
    KeyedRateLimiter,
    fetch_text_with_retry,
)
from workday_discovery.models import DiscoveryCandidate
from workday_discovery.parser import extract_workday_hostname, parse_workday_url
from workday_discovery.storage import DiscoveryStore

COLLINFO_URL = "https://index.commoncrawl.org/collinfo.json"
WEB_GRAPHS_URL = "https://commoncrawl.org/web-graphs"
CC_DATA_BASE = "https://data.commoncrawl.org"
DEFAULT_CC_DOMAINS: tuple[str, ...] = ("myworkdayjobs.com", "myworkdaysite.com")
CC_RETRY_STATUSES = RETRYABLE_STATUS_CODES | frozenset({400})

_GRAPH_RELEASE_RE = re.compile(r"https://data\.commoncrawl\.org/projects/hyperlinkgraph/(cc-main-[^/]+)/index\.html")


async def fetch_crawl_collections(client: httpx.AsyncClient) -> list[dict]:
    """Return Common Crawl collection metadata ordered newest-first."""
    resp = await fetch_text_with_retry(client, COLLINFO_URL)
    resp.raise_for_status()
    return resp.json()


async def discover_common_crawl(
    store: DiscoveryStore,
    *,
    num_crawls: int = 3,
    crawl_ids: Sequence[str] | None = None,
    domains: Sequence[str] = DEFAULT_CC_DOMAINS,
    max_pages_per_domain: int | None = None,
    concurrency: int = 1,
    min_interval: float = 1.0,
    include_nonprod: bool = False,
) -> dict[str, int]:
    """Query Common Crawl CDX API across recent crawls with page-level checkpointing."""
    limiter = KeyedRateLimiter(min_interval)
    stats = {"crawls_scanned": 0, "pages_fetched": 0, "portals_inserted": 0, "portals_updated": 0, "errors": 0}

    async with httpx.AsyncClient(
        timeout=30.0,
        headers={"User-Agent": DEFAULT_USER_AGENT},
        follow_redirects=True,
        limits=httpx.Limits(max_keepalive_connections=0),
    ) as client:
        try:
            collections = await fetch_crawl_collections(client)
        except Exception:
            if not crawl_ids:
                raise
            collections = []
        api_by_id = {c["id"]: c["cdx-api"] for c in collections}

        if crawl_ids:
            targets = [(cid, api_by_id.get(cid, f"https://index.commoncrawl.org/{cid}-index")) for cid in crawl_ids]
        else:
            targets = [(c["id"], c["cdx-api"]) for c in collections[:num_crawls]]

        sem = asyncio.Semaphore(concurrency)

        for crawl_id, cdx_api in targets:
            stats["crawls_scanned"] += 1
            for domain in domains:
                ckpt_key = f"cc:{crawl_id}:{domain}"
                ckpt = store.get_checkpoint(ckpt_key) or {"completed_pages": []}
                done_pages: set[int] = set(ckpt.get("completed_pages", []))
                prev_total = ckpt.get("total_pages")
                if prev_total is not None:
                    capped_prev = int(prev_total) if max_pages_per_domain is None else min(int(prev_total), max_pages_per_domain)
                    if all(p in done_pages for p in range(capped_prev)):
                        continue

                count_url = f"{cdx_api}?url={domain}&matchType=domain&output=json&showNumPages=true"
                try:
                    count_resp = await fetch_text_with_retry(
                        client,
                        count_url,
                        limiter=limiter,
                        limit_key="cc",
                        max_attempts=5,
                        base_backoff=2.0,
                        retry_statuses=CC_RETRY_STATUSES,
                    )
                except Exception:
                    stats["errors"] += 1
                    continue
                if count_resp.status_code == 404:
                    continue
                if count_resp.status_code >= 400:
                    stats["errors"] += 1
                    continue
                total_pages = int(count_resp.json().get("pages", 0))
                if max_pages_per_domain is not None:
                    total_pages = min(total_pages, max_pages_per_domain)

                pending_pages = [p for p in range(total_pages) if p not in done_pages]
                if not pending_pages:
                    continue

                db_lock = asyncio.Lock()

                async def _process_page(page_num: int, api: str = cdx_api, dom: str = domain) -> None:
                    page_url = f"{api}?url={dom}&matchType=domain&output=json&page={page_num}&fl=url,status"
                    try:
                        async with sem:
                            resp = await fetch_text_with_retry(
                                client,
                                page_url,
                                limiter=limiter,
                                limit_key="cc",
                                max_attempts=5,
                                base_backoff=2.0,
                                retry_statuses=CC_RETRY_STATUSES,
                            )
                    except Exception:
                        async with db_lock:
                            stats["errors"] += 1
                        return

                    if resp.status_code == 404:
                        cands: list[DiscoveryCandidate] = []
                    elif resp.status_code >= 400:
                        async with db_lock:
                            stats["errors"] += 1
                        return
                    else:
                        cands = []
                        for line in resp.text.splitlines():
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                row = json.loads(line)
                            except json.JSONDecodeError:
                                continue
                            portal = parse_workday_url(row.get("url", ""), include_nonprod=include_nonprod)
                            if portal is not None:
                                cands.append(DiscoveryCandidate(portal=portal, source=f"common_crawl:{crawl_id}"))

                    async with db_lock:
                        if cands:
                            ins, upd = store.upsert_candidates(cands)
                            stats["portals_inserted"] += ins
                            stats["portals_updated"] += upd
                        done_pages.add(page_num)
                        stats["pages_fetched"] += 1
                        store.set_checkpoint(
                            ckpt_key,
                            {"completed_pages": sorted(done_pages), "total_pages": total_pages},
                        )

                await asyncio.gather(*(_process_page(p) for p in pending_pages))

    return stats


def _reverse_host(reversed_host: str) -> str:
    return ".".join(reversed(reversed_host.split(".")))


async def _peek_first_reversed_host(client: httpx.AsyncClient, url: str) -> str | None:
    """Read only the first few KB of a gzipped vertex part to inspect its starting host."""
    try:
        resp = await fetch_text_with_retry(
            client,
            url,
            headers={"Range": "bytes=0-16384"},
            max_attempts=5,
            base_backoff=1.5,
        )
    except Exception:
        return None
    if resp.status_code not in (200, 206):
        return None
    decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        text = decomp.decompress(resp.content).decode("utf-8", errors="replace")
    except zlib.error:
        return None
    first_line = text.splitlines()[0] if text.splitlines() else ""
    parts = first_line.split("\t")
    return parts[1].strip().lower() if len(parts) >= 2 else None


async def _find_target_part_indices(
    client: httpx.AsyncClient,
    part_urls: list[str],
    target_prefix: str = "com.myworkdayjobs.",
) -> list[int]:
    """Binary-search sorted host-vertex partitions to locate parts overlapping target_prefix."""
    if not part_urls:
        return []
    first_hosts: dict[int, str | None] = {}

    async def _get_start(idx: int) -> str | None:
        if idx not in first_hosts:
            first_hosts[idx] = await _peek_first_reversed_host(client, part_urls[idx])
        return first_hosts[idx]

    probe0 = await _get_start(0)
    if probe0 is None:
        return []

    # Binary search for the rightmost part whose first_host <= target_prefix
    lo, hi = 0, len(part_urls) - 1
    start_idx = 0
    while lo <= hi:
        mid = (lo + hi) // 2
        val = await _get_start(mid)
        if val is None:
            # Probe adjacent index instead of falling back to all partitions
            val = await _get_start(mid - 1) if mid > 0 else None
            if val is None:
                hi = mid - 1
                continue
        if val < target_prefix:
            start_idx = mid
            lo = mid + 1
        else:
            hi = mid - 1

    # Walk forward from start_idx until a part starts strictly past "com.myworkdayjobs/"
    upper_bound = "com.myworkdayjobs/"
    selected: list[int] = []
    for idx in range(start_idx, len(part_urls)):
        val = await _get_start(idx)
        if val is not None and val > upper_bound:
            break
        selected.append(idx)
    return selected


async def discover_common_crawl_host_graph(
    store: DiscoveryStore,
    *,
    release_id: str | None = None,
    num_releases: int = 1,
    release_step: int = 3,
    max_parts: int | None = None,
    include_nonprod: bool = False,
) -> dict[str, int]:
    """Scan Common Crawl Host Hyperlink Graph vertices for linked Workday hostnames.

    When release_id is None, selects `num_releases` snapshots spaced by `release_step`
    (since monthly web graphs aggregate rolling 3-month windows).
    """
    stats = {"releases_scanned": 0, "parts_scanned": 0, "hosts_added": 0}
    async with httpx.AsyncClient(
        timeout=60.0,
        headers={"User-Agent": DEFAULT_USER_AGENT},
        follow_redirects=True,
    ) as client:
        if release_id is not None:
            target_releases = [release_id]
        else:
            web_resp = await fetch_text_with_retry(client, WEB_GRAPHS_URL)
            web_resp.raise_for_status()
            all_releases: list[str] = []
            for rel in _GRAPH_RELEASE_RE.findall(web_resp.text):
                if rel not in all_releases:
                    all_releases.append(rel)
            if not all_releases:
                raise RuntimeError("Could not locate any Common Crawl hyperlink graph release")
            target_releases = all_releases[:: max(1, release_step)][:num_releases]

        for rel_id in target_releases:
            rel_done_key = f"cc_graph:{rel_id}:done"
            if max_parts is None and store.get_checkpoint(rel_done_key):
                continue

            stats["releases_scanned"] += 1
            paths_url = f"{CC_DATA_BASE}/projects/hyperlinkgraph/{rel_id}/host/{rel_id}-host-vertices.paths.gz"
            paths_resp = await fetch_text_with_retry(client, paths_url)
            paths_resp.raise_for_status()
            part_rel_paths = zlib.decompress(paths_resp.content, 16 + zlib.MAX_WBITS).decode("utf-8").splitlines()
            part_urls = [f"{CC_DATA_BASE}/{p.lstrip('/')}" for p in part_rel_paths if p.strip()]

            indices = await _find_target_part_indices(client, part_urls, "com.myworkdayjobs.")
            if max_parts is not None:
                indices = indices[:max_parts]

            source_tag = f"cc_host_graph:{rel_id}"
            for idx in indices:
                ckpt_key = f"cc_graph:{rel_id}:part:{idx}"
                if store.get_checkpoint(ckpt_key):
                    continue

                found_hosts: list[tuple[str, str, str | None, str]] = []
                decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
                remainder = ""

                async with client.stream("GET", part_urls[idx]) as resp:
                    resp.raise_for_status()
                    async for chunk in resp.aiter_bytes():
                        text = remainder + decomp.decompress(chunk).decode("utf-8", errors="replace")
                        lines = text.splitlines(keepends=True)
                        if lines and not lines[-1].endswith("\n"):
                            remainder = lines.pop()
                        else:
                            remainder = ""
                        for line in lines:
                            if "myworkdayjobs" not in line:
                                continue
                            parts = line.strip().split("\t")
                            if len(parts) < 2:
                                continue
                            host_norm = _reverse_host(parts[1].strip().lower())
                            parsed = extract_workday_hostname(host_norm, include_nonprod=include_nonprod)
                            if parsed:
                                h, tenant, pod = parsed
                                found_hosts.append((h, tenant, pod, source_tag))

                if remainder and "myworkdayjobs" in remainder:
                    parts = remainder.strip().split("\t")
                    if len(parts) >= 2:
                        parsed = extract_workday_hostname(_reverse_host(parts[1].strip().lower()), include_nonprod=include_nonprod)
                        if parsed:
                            h, tenant, pod = parsed
                            found_hosts.append((h, tenant, pod, source_tag))

                if found_hosts:
                    stats["hosts_added"] += store.upsert_host_candidates(found_hosts)
                stats["parts_scanned"] += 1
                store.set_checkpoint(ckpt_key, {"done": True})

            if max_parts is None:
                store.set_checkpoint(rel_done_key, {"done": True})

    return stats
