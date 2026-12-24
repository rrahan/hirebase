"""Normalization helpers for identifiers, relative dates, work modes, and title tags."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_DAYS_AGO_RE = re.compile(r"(\d+)\s*\+?\s*day", re.IGNORECASE)
_REMOTE_RE = re.compile(r"\b(?:remote|work\s*from\s*home|wfh|telecommute|virtual|distributed)\b", re.IGNORECASE)
_HYBRID_RE = re.compile(r"\bhybrid\b", re.IGNORECASE)
_ONSITE_RE = re.compile(r"\b(?:on[-\s]?site|in[-\s]?office|in[-\s]?person)\b", re.IGNORECASE)

_TAG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("intern", re.compile(r"\b(?:intern|internship|co[-\s]?op)\b", re.IGNORECASE)),
    ("new_grad", re.compile(r"\b(?:new\s*grad|early\s*career|entry\s*level|graduate\s*program)\b", re.IGNORECASE)),
    ("senior", re.compile(r"\b(?:senior|sr\.?|lead|principal|staff|architect)\b", re.IGNORECASE)),
    ("manager", re.compile(r"\b(?:manager|director|vp|vice\s*president|head\s*of)\b", re.IGNORECASE)),
    ("software", re.compile(r"\b(?:software|developer|backend|frontend|full[-\s]?stack|devops|sre|swe)\b", re.IGNORECASE)),
    ("data", re.compile(r"\b(?:data|analytics|machine\s*learning|ml|ai|scientist|bi)\b", re.IGNORECASE)),
    ("product", re.compile(r"\b(?:product\s*manager|product\s*owner|pm\b)", re.IGNORECASE)),
    ("design", re.compile(r"\b(?:designer|ux|ui|graphic)\b", re.IGNORECASE)),
    ("finance", re.compile(r"\b(?:finance|accountant|accounting|audit|tax|treasury|fp&a)\b", re.IGNORECASE)),
    ("sales", re.compile(r"\b(?:sales|account\s*executive|business\s*development|bdr|sdr)\b", re.IGNORECASE)),
    ("operations", re.compile(r"\b(?:operations|warehouse|logistics|supply\s*chain|delivery|forklift)\b", re.IGNORECASE)),
    ("healthcare", re.compile(r"\b(?:nurse|rn|physician|pharmacist|therapist|clinical|medical)\b", re.IGNORECASE)),
    ("hr", re.compile(r"\b(?:recruiter|talent|human\s*resources|hrbp|people\s*ops)\b", re.IGNORECASE)),
    ("security", re.compile(r"\b(?:security|cyber|infosec|iam|soc\s*analyst)\b", re.IGNORECASE)),
)


def utc_now_iso(now: datetime | None = None) -> str:
    """Return canonical UTC ISO-8601 timestamp string to seconds precision."""
    ts = now or datetime.now(UTC)
    return ts.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def make_slug(name: str) -> str:
    """Convert an employer name or tenant string into a stable URL slug."""
    slug = _NON_ALNUM_RE.sub("-", (name or "").strip().lower()).strip("-")
    return slug or "company"


def hash_external_path(external_path: str) -> bytes:
    """Compact 16-byte SHA-256 digest used in local SQLite `known_jobs` diff cache."""
    return hashlib.sha256(external_path.encode("utf-8")).digest()[:16]


def make_job_id(board_id: str, external_path: str) -> str:
    """Deterministic 24-hex primary key for a job posting on a specific board."""
    return hashlib.sha256(f"{board_id}:{external_path}".encode("utf-8")).hexdigest()[:24]


def make_dedup_key(tenant: str, req_id: str | None) -> str | None:
    """Group identical requisitions listed across multiple boards of the same tenant."""
    if not req_id:
        return None
    cleaned = req_id.strip().lower()
    if not cleaned:
        return None
    return hashlib.sha256(f"{tenant.strip().lower()}|{cleaned}".encode("utf-8")).hexdigest()[:20]


def make_board_id(ats_type: str, tenant: str, site_id: str) -> str:
    """Canonical board ID shared across local cache and remote store."""
    return f"{ats_type.lower()}:{tenant.lower()}:{site_id.lower()}"


def parse_posted_approx(posted_label: str | None, *, now: datetime | None = None) -> str | None:
    """Convert Workday relative `postedOn` strings into approximate UTC ISO timestamps.

    Maps `"Posted 30+ Days Ago"` to `now - 45d` so stale bootstrap jobs never outrank
    genuinely recent postings on launch day.
    """
    if not posted_label:
        return None
    ref = (now or datetime.now(UTC)).astimezone(UTC)
    lowered = posted_label.strip().lower()

    if "today" in lowered or "just" in lowered:
        dt = ref
    elif "yesterday" in lowered:
        dt = ref - timedelta(days=1)
    elif "30+" in lowered:
        dt = ref - timedelta(days=45)
    else:
        match = _DAYS_AGO_RE.search(lowered)
        if not match:
            return None
        dt = ref - timedelta(days=int(match.group(1)))

    return dt.replace(hour=0, minute=0, second=0, microsecond=0).isoformat().replace("+00:00", "Z")


def infer_remote_type(title: str | None, locations_text: str | None, explicit: str | None = None) -> str:
    """Normalize remote/hybrid/onsite mode from explicit field or title/location heuristics."""
    if explicit:
        exp = explicit.strip().lower()
        if "remote" in exp or "telecommute" in exp:
            return "remote"
        if "hybrid" in exp:
            return "hybrid"
        if "on-site" in exp or "onsite" in exp or "office" in exp:
            return "onsite"

    haystack = f"{title or ''} {locations_text or ''}"
    if _HYBRID_RE.search(haystack):
        return "hybrid"
    if _REMOTE_RE.search(haystack):
        return "remote"
    if _ONSITE_RE.search(haystack):
        return "onsite"
    return "unknown"


def extract_title_tags(title: str | None) -> str:
    """Extract normalized space-separated role/seniority tokens for FTS5 indexing."""
    if not title:
        return ""
    matched = [tag for tag, pattern in _TAG_PATTERNS if pattern.search(title)]
    return " ".join(matched)


def extract_req_id(bullet_fields: list[str] | None, external_path: str) -> str | None:
    """Extract canonical requisition ID from Workday `bulletFields` or trailing path slug."""
    if bullet_fields:
        for item in bullet_fields:
            if isinstance(item, str):
                cleaned = item.strip()
                if cleaned and len(cleaned) <= 40:
                    return cleaned
    if "_" in external_path:
        tail = external_path.rsplit("_", 1)[-1].split("?")[0].strip("/")
        if tail and any(ch.isdigit() for ch in tail) and len(tail) <= 40:
            return tail
    return None
