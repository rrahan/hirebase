"""Layer 3: Reverse-crawler over company websites to discover Workday portals & CNAMEs."""

from __future__ import annotations

import asyncio
import csv
from collections.abc import Sequence
from pathlib import Path

import httpx

from workday_discovery.http_client import DEFAULT_USER_AGENT
from workday_discovery.models import DiscoveryCandidate
from workday_discovery.parser import extract_workday_portals_from_html, parse_workday_url
from workday_discovery.storage import DiscoveryStore

try:
    import dns.resolver

    HAS_DNSPYTHON = True
except ImportError:  # pragma: no cover
    dns = None  # type: ignore[assignment]
    HAS_DNSPYTHON = False

DEFAULT_CAREER_PATHS: tuple[str, ...] = ("/careers", "/jobs", "/about/careers", "/")
DEFAULT_CNAME_SUBDOMAINS: tuple[str, ...] = ("jobs", "careers")


def load_domains_file(path: str | Path) -> list[tuple[str, str | None]]:
    """Load company (domain, optional_company_name) pairs from a .txt or .csv file."""
    file_path = Path(path)
    entries: list[tuple[str, str | None]] = []
    seen: set[str] = set()

    if file_path.suffix.lower() == ".csv":
        with file_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                dom = norm.get("domain") or norm.get("website") or norm.get("url") or norm.get("host") or ""
                dom = dom.removeprefix("https://").removeprefix("http://").split("/")[0].lower()
                name = norm.get("company_name") or norm.get("company") or norm.get("name") or None
                if dom and "." in dom and dom not in seen:
                    seen.add(dom)
                    entries.append((dom, name))
        return entries

    for line in file_path.read_text(encoding="utf-8-sig").splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        # Handle Tranco-style "rank,domain" lines gracefully
        if "," in raw:
            raw = raw.split(",")[-1].strip()
        dom = raw.removeprefix("https://").removeprefix("http://").split("/")[0].lower()
        if dom and "." in dom and dom not in seen:
            seen.add(dom)
            entries.append((dom, None))
    return entries


def _resolve_workday_cname(hostname: str) -> str | None:
    """Return CNAME target if hostname aliases a Workday domain."""
    if not HAS_DNSPYTHON or dns is None:
        return None
    try:
        answers = dns.resolver.resolve(hostname, "CNAME", lifetime=3.0)
        for rdata in answers:
            target = str(rdata.target).rstrip(".").lower()
            if target.endswith(".myworkdayjobs.com") or target.endswith(".myworkdaysite.com"):
                return target
    except Exception:
        return None
    return None


async def _scan_single_company(
    client: httpx.AsyncClient,
    domain: str,
    company_name: str | None,
    *,
    paths: Sequence[str],
    check_cname: bool,
    include_nonprod: bool,
) -> list[DiscoveryCandidate]:
    found: dict[str, DiscoveryCandidate] = {}

    def _record(portal, source_tag: str) -> None:
        if portal and portal.portal_key not in found:
            found[portal.portal_key] = DiscoveryCandidate(
                portal=portal,
                source=source_tag,
                company_domain=domain,
                company_name=company_name,
            )

    candidate_urls: list[str] = [f"https://{domain}{p}" for p in paths]
    if check_cname:
        apex_domain = domain.removeprefix("www.")
        for sub in DEFAULT_CNAME_SUBDOMAINS:
            sub_host = f"{sub}.{apex_domain}"
            cname_target = await asyncio.to_thread(_resolve_workday_cname, sub_host)
            if cname_target:
                candidate_urls.insert(0, f"https://{sub_host}/")

    for url in candidate_urls:
        try:
            resp = await client.get(url)

            # 1. Final redirected URL itself might be on Workday
            final_url = str(resp.url)
            direct = parse_workday_url(final_url, include_nonprod=include_nonprod)
            if direct:
                _record(direct, "careers_redirect")
                break

            # 2. Scan HTML links, iframes, scripts, and /wday/cxs/ references
            if "html" in resp.headers.get("content-type", "").lower() or "<html" in resp.text[:500].lower():
                for portal in extract_workday_portals_from_html(resp.text, final_url, include_nonprod=include_nonprod):
                    _record(portal, "careers_html")
                if found:
                    break
        except Exception:
            continue

    return list(found.values())


async def discover_from_careers(
    store: DiscoveryStore,
    domains: Sequence[tuple[str, str | None]],
    *,
    paths: Sequence[str] = DEFAULT_CAREER_PATHS,
    concurrency: int = 20,
    timeout: float = 10.0,
    check_cname: bool = False,
    include_nonprod: bool = False,
    checkpoint_key: str | None = None,
) -> dict[str, int]:
    """Reverse-crawl corporate career pages to find direct links and custom Workday CNAMEs."""
    scanned_set: set[str] = set()
    if checkpoint_key:
        ckpt = store.get_checkpoint(checkpoint_key)
        if ckpt and isinstance(ckpt.get("scanned_domains"), list):
            scanned_set = set(ckpt["scanned_domains"])

    pending = [(d, n) for d, n in domains if d not in scanned_set]
    stats = {"domains_scanned": 0, "domains_skipped": len(domains) - len(pending), "portals_inserted": 0, "portals_updated": 0}
    if not pending:
        return stats

    sem = asyncio.Semaphore(concurrency)
    buffer: list[DiscoveryCandidate] = []
    unsaved_domains = 0
    lock = asyncio.Lock()

    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": DEFAULT_USER_AGENT},
    ) as client:

        async def _worker(dom: str, name: str | None) -> None:
            nonlocal unsaved_domains
            async with sem:
                cands = await _scan_single_company(
                    client,
                    dom,
                    name,
                    paths=paths,
                    check_cname=check_cname,
                    include_nonprod=include_nonprod,
                )
            async with lock:
                stats["domains_scanned"] += 1
                scanned_set.add(dom)
                unsaved_domains += 1
                if cands:
                    buffer.extend(cands)
                if len(buffer) >= 50 or (checkpoint_key and unsaved_domains >= 100):
                    if buffer:
                        ins, upd = store.upsert_candidates(buffer)
                        stats["portals_inserted"] += ins
                        stats["portals_updated"] += upd
                        buffer.clear()
                    if checkpoint_key:
                        store.set_checkpoint(checkpoint_key, {"scanned_domains": sorted(scanned_set)})
                    unsaved_domains = 0

        await asyncio.gather(*(_worker(d, n) for d, n in pending))

    if buffer:
        ins, upd = store.upsert_candidates(buffer)
        stats["portals_inserted"] += ins
        stats["portals_updated"] += upd
    if checkpoint_key and unsaved_domains > 0:
        store.set_checkpoint(checkpoint_key, {"scanned_domains": sorted(scanned_set)})

    return stats
