"""URL and HTML/JS parser normalizing all Workday career site patterns."""

from __future__ import annotations

import html as html_lib
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from workday_discovery.models import ParsedPortal

# Non-production cluster/environment labels (implementation, DR, sandbox, staging, etc.)
_NONPROD_HOST_RE = re.compile(
    r"(?:^|[.-])(impl|dr|sbx|sandbox|cp\d+|preview|stage|staging|uat|dev|test|aade)(?:[.-]|$)",
    re.IGNORECASE,
)

# Workday hosts: <tenant>.wd<N>.myworkdayjobs.com or <tenant>.myworkdayjobs.com
_MYWORKDAYJOBS_POD_RE = re.compile(
    r"^(?P<tenant>[a-z0-9-]+)\.(?P<pod>(?:[a-z0-9-]+-)?wd\d+)\.myworkdayjobs\.com$",
    re.IGNORECASE,
)
_MYWORKDAYJOBS_PODLESS_RE = re.compile(
    r"^(?P<tenant>[a-z0-9-]+)\.myworkdayjobs\.com$",
    re.IGNORECASE,
)

# Path-based portals: wd<N>.myworkdaysite.com/<locale?>/recruiting/<tenant>/<site_id>
_MYWORKDAYSITE_RE = re.compile(
    r"^(?:(?P<pod>(?:[a-z0-9-]+-)?wd\d+)\.)?myworkdaysite\.com$",
    re.IGNORECASE,
)

# CXS endpoint pattern: /wday/cxs/<tenant>/<site_id>(/jobs)?
_CXS_PATH_RE = re.compile(
    r"^/wday/cxs/(?P<tenant>[^/]+)/(?P<site_id>[^/]+)(?:/.*)?$",
    re.IGNORECASE,
)

# Locale prefix like en-US, de-DE, zh-Hans, or 2-letter lowercase code like en, de
_LOCALE_FULL_RE = re.compile(r"^[a-z]{2,3}[-_][A-Za-z]{2,4}(?:[-_][A-Za-z0-9]+)?$")
_LOCALE_SHORT_RE = re.compile(r"^[a-z]{2}$")

_IGNORED_TENANTS = frozenset(
    {"www", "api", "cdn", "static", "assets", "community", "help", "docs", "status"}
)
_IGNORED_SITE_SEGMENTS = frozenset(
    {
        "robots.txt",
        "sitemap.xml",
        "favicon.ico",
        "wday",
        "assets",
        "static",
        "job",
        "details",
        "apply",
        "login",
        "userhome",
        "maintenance-page",
        "error",
        "privacy",
        "terms",
        "cookie",
    }
)

# Regexes for scraping Workday references out of raw HTML, JS bundles, or text dumps
_RAW_WORKDAY_URL_RE = re.compile(
    r"https?://[a-z0-9.-]+\.(?:myworkdayjobs|myworkdaysite)\.com(?:/[^\s\"'<>\\)]*)?",
    re.IGNORECASE,
)
_RAW_CXS_REF_RE = re.compile(
    r"(https?://[a-z0-9.-]+)?(/wday/cxs/[a-z0-9_-]+/[a-z0-9_.-]+(?:/jobs)?)",
    re.IGNORECASE,
)
_POD_EXTRACT_RE = re.compile(r"\b(wd\d+)\b", re.IGNORECASE)


def is_nonprod_host(host: str) -> bool:
    """Return True if hostname belongs to an implementation, DR, or sandbox cluster."""
    host_lower = host.lower().split(":")[0]
    # Check subdomain labels before the base Workday domain
    prefix = re.sub(r"\.(?:myworkdayjobs|myworkdaysite)\.com$", "", host_lower)
    return bool(_NONPROD_HOST_RE.search(prefix))


def _extract_pod(host: str) -> str | None:
    match = _POD_EXTRACT_RE.search(host)
    return match.group(1).lower() if match else None


def _is_valid_site_segment(segment: str) -> bool:
    if not segment or segment.lower() in _IGNORED_SITE_SEGMENTS:
        return False
    if "." in segment and segment.lower().endswith((".js", ".css", ".png", ".jpg", ".svg", ".ico", ".xml", ".txt", ".html")):
        return False
    return True


def _strip_locale_prefix(segments: list[str]) -> list[str]:
    if not segments:
        return segments
    first = segments[0]
    if _LOCALE_FULL_RE.match(first):
        return segments[1:]
    # Only strip a bare 2-letter lowercase segment (e.g. /en/Careers) when a site segment follows
    if _LOCALE_SHORT_RE.match(first) and len(segments) >= 2 and segments[1].lower() not in {"job", "jobs", "details", "apply"}:
        return segments[1:]
    return segments


def _build_portal(
    *,
    host: str,
    tenant: str,
    site_id: str,
    portal_type: str,
    pod: str | None,
    sample_url: str,
) -> ParsedPortal | None:
    tenant_clean = tenant.strip()
    site_clean = site_id.strip()
    if not tenant_clean or tenant_clean.lower() in _IGNORED_TENANTS:
        return None
    if not _is_valid_site_segment(site_clean):
        return None

    host_clean = host.lower().split(":")[0]
    if portal_type == "myworkdaysite":
        base_url = f"https://{host_clean}/recruiting/{tenant_clean}/{site_clean}"
    else:
        base_url = f"https://{host_clean}/{site_clean}"
    cxs_url = f"https://{host_clean}/wday/cxs/{tenant_clean}/{site_clean}/jobs"

    return ParsedPortal(
        host=host_clean,
        tenant=tenant_clean,
        site_id=site_clean,
        portal_type=portal_type,
        pod=pod.lower() if pod else _extract_pod(host_clean),
        base_url=base_url,
        cxs_url=cxs_url,
        sample_url=sample_url,
        is_nonprod=is_nonprod_host(host_clean),
    )


def parse_workday_url(raw_url: str, *, include_nonprod: bool = False) -> ParsedPortal | None:
    """Parse any Workday career/CXS URL into a canonical ParsedPortal, or None if invalid.

    Supports:
    - https://<tenant>.wd<N>.myworkdayjobs.com/<locale?>/<site_id>/...
    - https://<tenant>.myworkdayjobs.com/<locale?>/<site_id>/...
    - https://wd<N>.myworkdaysite.com/<locale?>/recruiting/<tenant>/<site_id>/...
    - https://<any-host>/wday/cxs/<tenant>/<site_id>/...
    """
    if not raw_url:
        return None
    url = raw_url.strip()
    if not url.startswith(("http://", "https://")):
        if url.startswith("//"):
            url = f"https:{url}"
        elif "." in url.split("/")[0]:
            url = f"https://{url}"
        else:
            return None

    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None

    path = parsed.path or "/"
    cxs_match = _CXS_PATH_RE.match(path)

    # 1. Explicit /wday/cxs/<tenant>/<site_id> URL (works on Workday or custom CNAME hosts)
    if cxs_match:
        tenant = cxs_match.group("tenant")
        site_id = cxs_match.group("site_id")
        if host.endswith(".myworkdaysite.com") or host == "myworkdaysite.com":
            portal_type = "myworkdaysite"
        elif host.endswith(".myworkdayjobs.com") or host == "myworkdayjobs.com":
            portal_type = "myworkdayjobs"
        else:
            portal_type = "custom_cxs"
        portal = _build_portal(
            host=host,
            tenant=tenant,
            site_id=site_id,
            portal_type=portal_type,
            pod=_extract_pod(host),
            sample_url=url,
        )
        if portal and (include_nonprod or not portal.is_nonprod):
            return portal
        return None

    segments = [seg for seg in path.split("/") if seg]
    if not segments:
        return None

    # 2. Path-based myworkdaysite.com/<locale?>/recruiting/<tenant>/<site_id>
    site_host_match = _MYWORKDAYSITE_RE.match(host)
    if site_host_match:
        trimmed = _strip_locale_prefix(segments)
        if len(trimmed) >= 3 and trimmed[0].lower() == "recruiting":
            portal = _build_portal(
                host=host,
                tenant=trimmed[1],
                site_id=trimmed[2],
                portal_type="myworkdaysite",
                pod=site_host_match.group("pod"),
                sample_url=url,
            )
            if portal and (include_nonprod or not portal.is_nonprod):
                return portal
        return None

    # 3. Subdomain myworkdayjobs.com (<tenant>.wd<N>.myworkdayjobs.com or <tenant>.myworkdayjobs.com)
    pod_match = _MYWORKDAYJOBS_POD_RE.match(host)
    podless_match = None if pod_match else _MYWORKDAYJOBS_PODLESS_RE.match(host)
    host_match = pod_match or podless_match
    if not host_match:
        return None

    # Ignore bare cluster hostnames like wd5.myworkdayjobs.com (where tenant would look like wd5)
    tenant = host_match.group("tenant")
    if re.fullmatch(r"(?:[a-z0-9-]+-)?wd\d+", tenant, re.IGNORECASE):
        return None

    pod = pod_match.group("pod") if pod_match else None
    trimmed = _strip_locale_prefix(segments)
    if not trimmed:
        return None

    portal = _build_portal(
        host=host,
        tenant=tenant,
        site_id=trimmed[0],
        portal_type="myworkdayjobs",
        pod=pod,
        sample_url=url,
    )
    if portal and (include_nonprod or not portal.is_nonprod):
        return portal
    return None


def extract_workday_hostname(raw_url_or_host: str, *, include_nonprod: bool = False) -> tuple[str, str, str | None] | None:
    """Extract (host, tenant, pod) from a host-only lead (e.g. Hyperlink Graph).

    Returns None for bare cluster domains, non-Workday hosts, or non-prod hosts.
    """
    value = raw_url_or_host.strip().lower()
    if "://" in value:
        try:
            value = urlparse(value).hostname or ""
        except ValueError:
            return None
    value = value.split("/")[0].split(":")[0]
    if not value:
        return None

    pod_match = _MYWORKDAYJOBS_POD_RE.match(value)
    podless_match = None if pod_match else _MYWORKDAYJOBS_PODLESS_RE.match(value)
    match = pod_match or podless_match
    if not match:
        return None

    tenant = match.group("tenant")
    if tenant in _IGNORED_TENANTS or re.fullmatch(r"(?:[a-z0-9-]+-)?wd\d+", tenant):
        return None
    if not include_nonprod and is_nonprod_host(value):
        return None

    pod = pod_match.group("pod") if pod_match else None
    return value, tenant, pod


def extract_workday_portals_from_html(
    html_text: str,
    base_url: str,
    *,
    include_nonprod: bool = False,
) -> list[ParsedPortal]:
    """Scan HTML, links, iframes, and inline scripts for Workday URLs and /wday/cxs/ refs."""
    if not html_text:
        return []

    found: dict[str, ParsedPortal] = {}

    def _add(candidate_url: str | None) -> None:
        if not candidate_url:
            return
        portal = parse_workday_url(candidate_url, include_nonprod=include_nonprod)
        if portal and portal.portal_key not in found:
            found[portal.portal_key] = portal

    def _safe_join(candidate: str) -> str | None:
        try:
            return urljoin(base_url, candidate)
        except ValueError:
            return None

    soup = BeautifulSoup(html_text, "html.parser")
    for tag, attr in (("a", "href"), ("iframe", "src"), ("link", "href"), ("script", "src"), ("form", "action")):
        for el in soup.find_all(tag):
            val = el.get(attr)
            if isinstance(val, str) and val.strip():
                _add(_safe_join(val.strip()))

    # Scan unescaped raw text/inline scripts for embedded URLs or relative /wday/cxs/ paths
    unescaped = html_lib.unescape(html_text).replace("\\/", "/")
    for match in _RAW_WORKDAY_URL_RE.finditer(unescaped):
        _add(match.group(0).rstrip(".,;:\"'"))

    for match in _RAW_CXS_REF_RE.finditer(unescaped):
        origin, cxs_path = match.group(1), match.group(2)
        target = f"{origin}{cxs_path}" if origin else _safe_join(cxs_path)
        _add(target)

    return list(found.values())
