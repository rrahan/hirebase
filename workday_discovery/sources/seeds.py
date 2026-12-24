"""Layer 4: Import Workday portals from curated open-source datasets and seed files."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import httpx

from workday_discovery.http_client import DEFAULT_USER_AGENT, fetch_text_with_retry
from workday_discovery.models import DiscoveryCandidate
from workday_discovery.parser import parse_workday_url
from workday_discovery.storage import DiscoveryStore

_URL_IN_TEXT_RE = re.compile(
    r"https?://[a-z0-9.-]+\.(?:myworkdayjobs|myworkdaysite)\.com[^\s\"'<>\\),]*",
    re.IGNORECASE,
)


def parse_seed_payload(
    raw_text: str,
    *,
    suffix: str = ".txt",
    source_name: str = "seed",
    include_nonprod: bool = False,
) -> list[DiscoveryCandidate]:
    """Extract DiscoveryCandidates from JSON, CSV, or arbitrary line/URL text."""
    candidates: list[DiscoveryCandidate] = []

    def _maybe_add(url: str, company_name: str | None = None, company_domain: str | None = None) -> None:
        portal = parse_workday_url(url, include_nonprod=include_nonprod)
        if portal is not None:
            candidates.append(
                DiscoveryCandidate(
                    portal=portal,
                    source=source_name,
                    company_name=company_name,
                    company_domain=company_domain,
                )
            )

    ext = suffix.lower()
    if ext == ".json":
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            for item in data:
                if isinstance(item, str):
                    _maybe_add(item)
                elif isinstance(item, dict):
                    name = item.get("company_name") or item.get("company") or item.get("name")
                    dom = item.get("company_domain") or item.get("domain")
                    for key in ("url", "cxs_url", "base_url", "career_url", "careers_url", "apply_url"):
                        val = item.get(key)
                        if isinstance(val, str):
                            _maybe_add(val, company_name=name, company_domain=dom)
                    # Also handle explicit {host, tenant, site_id} objects
                    host = item.get("host")
                    tenant = item.get("tenant")
                    site_id = item.get("site_id")
                    if isinstance(host, str) and isinstance(tenant, str) and isinstance(site_id, str):
                        _maybe_add(f"https://{host}/wday/cxs/{tenant}/{site_id}/jobs", company_name=name, company_domain=dom)
            if candidates:
                return candidates

    if ext == ".csv":
        rows = list(csv.DictReader(raw_text.splitlines()))
        for row in rows:
            norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            name = norm.get("company_name") or norm.get("company") or norm.get("name") or None
            dom = norm.get("company_domain") or norm.get("domain") or None
            for val in norm.values():
                if "myworkday" not in val.lower() and "/wday/cxs/" not in val.lower():
                    continue
                urls_in_val = [m.group(0) for m in _URL_IN_TEXT_RE.finditer(val)]
                if urls_in_val:
                    for u in urls_in_val:
                        _maybe_add(u, company_name=name, company_domain=dom)
                else:
                    _maybe_add(val, company_name=name, company_domain=dom)
        if candidates:
            return candidates

    # Fallback: extract every Workday URL from raw text / JSON / markdown
    for match in _URL_IN_TEXT_RE.finditer(raw_text):
        _maybe_add(match.group(0))
    return candidates


def import_seeds_from_file(
    store: DiscoveryStore,
    file_path: str | Path,
    *,
    source_name: str | None = None,
    include_nonprod: bool = False,
) -> dict[str, int]:
    """Load Workday seed URLs from a local .txt, .csv, .json, or .md file."""
    path = Path(file_path)
    raw_text = path.read_text(encoding="utf-8-sig")
    src = source_name or f"seed:{path.name}"
    cands = parse_seed_payload(raw_text, suffix=path.suffix, source_name=src, include_nonprod=include_nonprod)
    ins, upd = store.upsert_candidates(cands)
    return {"candidates_parsed": len(cands), "portals_inserted": ins, "portals_updated": upd}


async def import_seeds_from_url(
    store: DiscoveryStore,
    url: str,
    *,
    source_name: str | None = None,
    include_nonprod: bool = False,
) -> dict[str, int]:
    """Download and import Workday URLs from a remote raw JSON/CSV/TXT dataset."""
    suffix = Path(url.split("?")[0]).suffix or ".txt"
    async with httpx.AsyncClient(
        timeout=30.0,
        follow_redirects=True,
        headers={"User-Agent": DEFAULT_USER_AGENT},
    ) as client:
        resp = await fetch_text_with_retry(client, url)
        resp.raise_for_status()
    src = source_name or f"seed_url:{url.split('/')[-1]}"
    cands = parse_seed_payload(resp.text, suffix=suffix, source_name=src, include_nonprod=include_nonprod)
    ins, upd = store.upsert_candidates(cands)
    return {"candidates_parsed": len(cands), "portals_inserted": ins, "portals_updated": upd}
