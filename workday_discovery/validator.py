"""Live Workday CXS API validator and host-only site_id prober."""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Sequence

import httpx

from workday_discovery.http_client import DEFAULT_USER_AGENT, KeyedRateLimiter
from workday_discovery.models import (
    DiscoveryCandidate,
    ParsedPortal,
    PortalRecord,
    ValidationResult,
    ValidationStatus,
)
from workday_discovery.parser import parse_workday_url
from workday_discovery.storage import DiscoveryStore

try:
    from curl_cffi.requests import AsyncSession as CurlAsyncSession

    HAS_CURL_CFFI = True
except ImportError:  # pragma: no cover - optional fallback
    CurlAsyncSession = None  # type: ignore[assignment]
    HAS_CURL_CFFI = False

DEFAULT_SITE_ID_GUESSES: tuple[str, ...] = (
    "{tenant}",
    "External",
    "Careers",
    "{tenant}Careers",
    "{tenant}_Careers",
    "External_Careers",
    "External_Career_Site",
    "{tenant}_External",
    "Search",
    "Jobs",
    "{tenant}Jobs",
    "ExternalCareers",
    "{tenant}External",
)

EXTENDED_SITE_ID_GUESSES: tuple[str, ...] = (
    "{tenant}-careers",
    "{tenant}_External_Career_Site",
    "{tenant}_External_Careers",
    "broadbean_external",
    "{tenant}_Jobs",
    "Ext",
    "{tenant}CareerSite",
    "Campus",
    "Global",
    "{tenant}_career_site",
    "{tenant}-jobs",
    "{tenant}_Career",
    "{tenant}CareerPage",
    "University",
    "Staff",
    "ExternalCareerSite",
    "early_careers",
    "ExternalSite",
    "{tenant}_Campus",
    "CareerOpportunities",
    "{tenant}_Global_Careers",
    "Faculty",
    "External_Career",
    "{tenant}US",
    "CorporateCareers",
    "{tenant}EarlyCareers",
    "equest",
    "career",
    "Linkedin",
    "Corporate",
    "{tenant}1",
    "{tenant}ExternalCareerSite",
    "Opportunities",
    "SearchJobs",
    "External_Site",
    "{tenant}career",
)


def _is_maintenance_location(location: str | None) -> bool:
    if not location:
        return False
    lowered = location.lower()
    return "maintenance-page" in lowered or "/wday/drs/outage" in lowered


def classify_cxs_response(
    status_code: int,
    headers: dict[str, str],
    body_text: str,
    portal_key: str,
) -> ValidationResult:
    """Classify a non-redirected POST /wday/cxs/<tenant>/<site_id>/jobs response."""
    lowered_headers = {k.lower(): v for k, v in headers.items()}
    location = lowered_headers.get("location")

    if status_code in (301, 302, 303, 307, 308):
        if _is_maintenance_location(location):
            return ValidationResult(
                portal_key=portal_key,
                status=ValidationStatus.MAINTENANCE,
                http_status=status_code,
                error=f"Workday maintenance redirect -> {location}",
            )
        return ValidationResult(
            portal_key=portal_key,
            status=ValidationStatus.INVALID,
            http_status=status_code,
            error=f"Unexpected redirect -> {location}",
        )

    if status_code == 503:
        return ValidationResult(
            portal_key=portal_key,
            status=ValidationStatus.MAINTENANCE,
            http_status=status_code,
            error="HTTP 503",
        )

    if status_code == 429:
        return ValidationResult(
            portal_key=portal_key,
            status=ValidationStatus.RATE_LIMITED,
            http_status=status_code,
            error="HTTP 429 rate limited",
        )

    if status_code == 200:
        try:
            payload = json.loads(body_text)
        except json.JSONDecodeError:
            return ValidationResult(
                portal_key=portal_key,
                status=ValidationStatus.INVALID,
                http_status=status_code,
                error="Expected JSON from CXS endpoint, got non-JSON body",
            )
        if isinstance(payload, dict) and ("total" in payload or "jobPostings" in payload):
            total = payload.get("total")
            return ValidationResult(
                portal_key=portal_key,
                status=ValidationStatus.ACTIVE,
                http_status=status_code,
                job_count=int(total) if isinstance(total, int) else None,
            )
        return ValidationResult(
            portal_key=portal_key,
            status=ValidationStatus.INVALID,
            http_status=status_code,
            error="JSON missing total/jobPostings fields",
        )

    return ValidationResult(
        portal_key=portal_key,
        status=ValidationStatus.INVALID,
        http_status=status_code,
        error=f"HTTP {status_code}",
    )


class CxsClient:
    """Transport abstraction preferring curl_cffi (Chrome TLS) with httpx fallback."""

    def __init__(self, *, timeout: float = 10.0, use_curl_cffi: bool = True) -> None:
        self.timeout = timeout
        self.use_curl_cffi = use_curl_cffi and HAS_CURL_CFFI
        self._curl_session = None
        self._httpx_client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> CxsClient:
        if self.use_curl_cffi and CurlAsyncSession is not None:
            self._curl_session = CurlAsyncSession(impersonate="chrome", timeout=self.timeout)
        else:
            self._httpx_client = httpx.AsyncClient(
                follow_redirects=False,
                timeout=self.timeout,
                headers={"User-Agent": DEFAULT_USER_AGENT},
            )
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._curl_session is not None:
            await self._curl_session.close()
        if self._httpx_client is not None:
            await self._httpx_client.aclose()

    async def post_jobs(self, cxs_url: str, *, origin_host: str) -> tuple[int, dict[str, str], str]:
        """POST limit=1 query to a Workday CXS endpoint without following redirects."""
        payload = {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Origin": f"https://{origin_host}",
        }
        if self._curl_session is not None:
            resp = await self._curl_session.post(
                cxs_url,
                json=payload,
                headers=headers,
                allow_redirects=False,
                discard_cookies=True,
            )
            return resp.status_code, dict(resp.headers), resp.text

        assert self._httpx_client is not None
        resp = await self._httpx_client.post(cxs_url, json=payload, headers=headers)
        return resp.status_code, dict(resp.headers), resp.text


async def probe_single_portal(
    client: CxsClient,
    portal_key: str,
    cxs_url: str,
    host: str,
    *,
    limiter: KeyedRateLimiter,
    pod_key: str,
    max_429_retries: int = 2,
) -> ValidationResult:
    """Validate one portal with per-pod pacing and bounded 429 retry."""
    for attempt in range(max_429_retries + 1):
        await limiter.wait(pod_key)
        try:
            status_code, headers, body = await client.post_jobs(cxs_url, origin_host=host)
        except Exception as exc:
            if attempt < max_429_retries:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            return ValidationResult(
                portal_key=portal_key,
                status=ValidationStatus.ERROR,
                error=str(exc),
            )

        result = classify_cxs_response(status_code, headers, body, portal_key)
        if result.status == ValidationStatus.RATE_LIMITED and attempt < max_429_retries:
            await asyncio.sleep(3.0 * (2**attempt) + random.uniform(0.2, 1.0))
            continue
        return result

    return ValidationResult(portal_key=portal_key, status=ValidationStatus.RATE_LIMITED, http_status=429)


async def validate_portals(
    store: DiscoveryStore,
    *,
    statuses: tuple[str, ...] = (
        ValidationStatus.UNVERIFIED.value,
        ValidationStatus.MAINTENANCE.value,
        ValidationStatus.RATE_LIMITED.value,
        ValidationStatus.ERROR.value,
    ),
    limit: int | None = None,
    concurrency: int = 6,
    per_pod_delay: float = 0.6,
    use_curl_cffi: bool = True,
) -> dict[str, int]:
    """Validate eligible stored portals against live CXS endpoints and persist results."""
    portals: list[PortalRecord] = store.get_portals_for_validation(statuses=statuses, limit=limit)
    if not portals:
        return {}

    limiter = KeyedRateLimiter(per_pod_delay)
    sem = asyncio.Semaphore(concurrency)
    counts: dict[str, int] = {}
    batch_buffer: list[ValidationResult] = []
    buffer_lock = asyncio.Lock()

    async def _worker(rec: PortalRecord, client: CxsClient) -> None:
        pod_bucket = rec.pod or rec.host
        async with sem:
            res = await probe_single_portal(
                client,
                rec.portal_key,
                rec.cxs_url,
                rec.host,
                limiter=limiter,
                pod_key=pod_bucket,
            )
        async with buffer_lock:
            counts[res.status.value] = counts.get(res.status.value, 0) + 1
            batch_buffer.append(res)
            if len(batch_buffer) >= 50:
                store.record_validation_results(batch_buffer)
                batch_buffer.clear()

    async with CxsClient(use_curl_cffi=use_curl_cffi) as client:
        await asyncio.gather(*(_worker(rec, client) for rec in portals))

    if batch_buffer:
        store.record_validation_results(batch_buffer)

    return counts


async def probe_host_candidates(
    store: DiscoveryStore,
    *,
    limit: int | None = None,
    concurrency: int = 4,
    per_pod_delay: float = 0.8,
    site_id_templates: Sequence[str] = DEFAULT_SITE_ID_GUESSES,
    include_probed: bool = False,
    use_curl_cffi: bool = True,
) -> dict[str, int]:
    """Probe host-only leads (e.g. from Host Graph) with common Workday site_id patterns."""
    hosts = store.list_unprobed_hosts(limit=limit, include_probed=include_probed)
    if not hosts:
        return {"hosts_checked": 0, "portals_found": 0}

    limiter = KeyedRateLimiter(per_pod_delay)
    sem = asyncio.Semaphore(concurrency)
    portals_found = 0
    hosts_checked = 0
    probed_hosts: list[str] = []
    lock = asyncio.Lock()

    async def _probe_host(host: str, tenant: str, pod: str | None, client: CxsClient) -> None:
        nonlocal portals_found, hosts_checked
        pod_bucket = pod or host
        seen_guesses: set[str] = set()
        aborted_temporarily = False
        async with sem:
            for tmpl in site_id_templates:
                guess = tmpl.format(tenant=tenant)
                if guess.lower() in seen_guesses:
                    continue
                seen_guesses.add(guess.lower())

                portal: ParsedPortal | None = parse_workday_url(f"https://{host}/{guess}")
                if portal is None:
                    continue

                res = await probe_single_portal(
                    client,
                    portal.portal_key,
                    portal.cxs_url,
                    portal.host,
                    limiter=limiter,
                    pod_key=pod_bucket,
                    max_429_retries=1,
                )
                if res.status == ValidationStatus.ACTIVE:
                    async with lock:
                        store.upsert_candidates([DiscoveryCandidate(portal=portal, source="host_probe")])
                        store.record_validation_results([res])
                        portals_found += 1
                    break
                if res.status in (ValidationStatus.MAINTENANCE, ValidationStatus.RATE_LIMITED):
                    # Do not exhaust guesses or mark probed when the pod itself is temporarily unavailable
                    aborted_temporarily = True
                    break
                if res.status == ValidationStatus.ERROR:
                    # Unreachable host / DNS / TLS failure applies to all site_id guesses on this host
                    break
        if not aborted_temporarily:
            async with lock:
                hosts_checked += 1
                probed_hosts.append(host)
                if len(probed_hosts) >= 50:
                    store.mark_hosts_probed(probed_hosts)
                    probed_hosts.clear()

    async with CxsClient(use_curl_cffi=use_curl_cffi) as client:
        await asyncio.gather(*(_probe_host(h, t, p, client) for h, t, p in hosts))

    if probed_hosts:
        store.mark_hosts_probed(probed_hosts)
    return {"hosts_checked": hosts_checked, "portals_found": portals_found}
