"""Core data models for Workday portal discovery and validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class ValidationStatus(StrEnum):
    """Lifecycle validation status for a discovered Workday portal."""

    UNVERIFIED = "unverified"
    ACTIVE = "active"
    MAINTENANCE = "maintenance"
    RATE_LIMITED = "rate_limited"
    INVALID = "invalid"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ParsedPortal:
    """Canonical representation extracted from any Workday career or CXS URL."""

    host: str
    tenant: str
    site_id: str
    portal_type: str  # "myworkdayjobs" | "myworkdaysite" | "custom_cxs"
    pod: str | None
    base_url: str
    cxs_url: str
    sample_url: str
    is_nonprod: bool = False

    @property
    def portal_key(self) -> str:
        """Stable deduplication key invariant to site_id casing and locale."""
        return f"{self.host.lower()}|{self.tenant.lower()}|{self.site_id.lower()}"


@dataclass(slots=True)
class DiscoveryCandidate:
    """Portal candidate tagged with source attribution and optional company metadata."""

    portal: ParsedPortal
    source: str
    company_domain: str | None = None
    company_name: str | None = None


@dataclass(slots=True)
class ValidationResult:
    """Outcome of probing a portal's live CXS /jobs endpoint."""

    portal_key: str
    status: ValidationStatus
    http_status: int | None = None
    job_count: int | None = None
    error: str | None = None


@dataclass(slots=True)
class PortalRecord:
    """Persisted Workday portal row retrieved from storage."""

    portal_key: str
    host: str
    tenant: str
    site_id: str
    pod: str | None
    portal_type: str
    base_url: str
    cxs_url: str
    sample_url: str | None
    company_domain: str | None
    company_name: str | None
    sources: list[str] = field(default_factory=list)
    first_seen_at: str | None = None
    last_seen_at: str | None = None
    validation_status: str = ValidationStatus.UNVERIFIED.value
    job_count: int | None = None
    http_status: int | None = None
    last_error: str | None = None
    validated_at: str | None = None
