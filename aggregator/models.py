"""ATS-agnostic data models for scheduling, crawling, deduplication, and remote sync."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class PollStatus(StrEnum):
    """Classification of an ATS HTTP poll or detail call."""

    OK = "ok"
    MAINTENANCE = "maintenance"
    RATE_LIMITED = "rate_limited"
    INVALID = "invalid"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class CompanyRecord:
    """Canonical employer identity shared across boards and ATS providers."""

    id: str
    canonical_name: str
    slug: str
    domain: str | None = None
    logo_url: str | None = None


@dataclass(frozen=True, slots=True)
class BoardConfig:
    """ATS-agnostic representation of a single career board."""

    id: str  # "{ats_type}:{tenant}:{site_id}"
    company_id: str
    company_name: str
    ats_type: str  # "workday" | "greenhouse" | "lever" | "ashby" | ...
    cluster_bucket: str  # "workday:wd1", "greenhouse:api", ...
    host: str
    tenant: str
    site_id: str
    base_url: str  # redirect_url derived as base_url + external_path
    config: dict[str, Any] = field(default_factory=dict)
    job_count_hint: int = 0
    company_domain: str | None = None


@dataclass(slots=True)
class JobSummary:
    """Lightweight job record extracted from an ATS list response (zero JD text)."""

    id: str
    board_id: str
    company_id: str
    ats_type: str
    external_path: str
    path_hash: bytes  # 16-byte SHA-256 prefix for compact local SQLite diff cache
    title: str
    company_name: str
    external_req_id: str | None = None
    dedup_key: str | None = None
    locations_text: str | None = None
    additional_locs: list[str] | None = None
    country_code: str | None = None
    remote_type: str = "unknown"
    time_type: str | None = None
    tags_text: str = ""
    posted_label: str | None = None
    posted_approx_at: str | None = None
    is_bootstrap: bool = False
    sort_at: str = ""
    first_seen_at: str = ""
    is_active: bool = True
    closed_at: str | None = None


@dataclass(slots=True)
class MetadataDetail:
    """Optional post-bootstrap metadata extracted from a detail endpoint (JD discarded)."""

    country_code: str | None = None
    additional_locs: list[str] | None = None
    location_text: str | None = None
    remote_type: str | None = None
    time_type: str | None = None
    start_date: str | None = None
    req_id: str | None = None


@dataclass(slots=True)
class HeadPageResult:
    """Outcome of fetching a single page from an ATS list endpoint."""

    status: PollStatus
    jobs: list[JobSummary] = field(default_factory=list)
    reported_total: int | None = None
    http_status: int | None = None
    facets: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


@dataclass(slots=True)
class FullSweepResult:
    """Outcome of a complete board sweep used by bootstrap and Reconciliation GC."""

    status: PollStatus
    jobs: list[JobSummary] = field(default_factory=list)
    reported_total: int | None = None
    pages_fetched: int = 0
    error: str | None = None

    @property
    def is_clean_for_gc(self) -> bool:
        """True only when every page returned OK and count aligns closely with reported total."""
        if self.status != PollStatus.OK or self.reported_total is None:
            return False
        tolerance = max(5, int(0.05 * self.reported_total))
        return abs(len(self.jobs) - self.reported_total) <= tolerance
