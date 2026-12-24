"""ATS-agnostic connector interface and registry."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from aggregator.models import BoardConfig, FullSweepResult, HeadPageResult, JobSummary, MetadataDetail


class HttpTransport(Protocol):
    """Minimal async HTTP interface allowing fake clients in tests."""

    async def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> tuple[int, dict[str, str], str]: ...

    async def get_text(
        self,
        url: str,
        headers: dict[str, str],
    ) -> tuple[int, dict[str, str], str]: ...


class BaseAtsConnector(Protocol):
    """Contract implemented by every ATS integration (Workday, Greenhouse, Lever, Ashby, etc.)."""

    ats_type: str
    supports_metadata_detail: bool

    def cluster_bucket(self, board: BoardConfig) -> str:
        """Return shared rate-limit key, e.g. 'workday:wd1', 'greenhouse:api'."""
        ...

    async def fetch_page(
        self,
        board: BoardConfig,
        transport: HttpTransport,
        *,
        offset: int = 0,
        applied_facets: dict[str, list[str]] | None = None,
        is_bootstrap: bool = False,
    ) -> HeadPageResult:
        """Fetch one paginated slice of listings without storing full JD text."""
        ...

    async def sweep_all_pages(
        self,
        board: BoardConfig,
        transport: HttpTransport,
        *,
        wait_fn: Callable[[str], Any] | None = None,
        is_bootstrap: bool = False,
    ) -> FullSweepResult:
        """Paginate every job on a board cleanly for bootstrap or Reconciliation GC."""
        ...

    async def fetch_metadata_detail(
        self,
        board: BoardConfig,
        job: JobSummary,
        transport: HttpTransport,
    ) -> MetadataDetail | None:
        """Optionally fetch structured metadata (country/additional locations/remote), discarding JD."""
        ...


class ConnectorRegistry:
    """Lookup table mapping `ats_type` strings to connector instances."""

    def __init__(self) -> None:
        self._connectors: dict[str, BaseAtsConnector] = {}

    def register(self, connector: BaseAtsConnector) -> None:
        self._connectors[connector.ats_type.lower()] = connector

    def get(self, ats_type: str) -> BaseAtsConnector:
        key = ats_type.lower()
        if key not in self._connectors:
            raise KeyError(f"No connector registered for ats_type={ats_type!r}")
        return self._connectors[key]

    @property
    def registered_types(self) -> list[str]:
        return sorted(self._connectors.keys())
