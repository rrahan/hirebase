"""Swappable RemoteStore contract and quota tracking (decoupled from Turso)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from aggregator.models import BoardConfig, CompanyRecord, JobSummary, MetadataDetail

logger = logging.getLogger(__name__)

SCHEMA_SQL_PATH = Path(__file__).with_name("schema.sql")


def load_schema_sql() -> str:
    """Return DDL statements from schema.sql."""
    return SCHEMA_SQL_PATH.read_text(encoding="utf-8")


@dataclass(slots=True)
class QuotaTracker:
    """Tracks estimated/observed monthly reads and writes and warns at 50% / 75%."""

    read_limit: int = 500_000_000
    write_limit: int = 10_000_000
    rows_read: int = 0
    rows_written: int = 0
    _warned_read_50: bool = False
    _warned_read_75: bool = False
    _warned_write_50: bool = False
    _warned_write_75: bool = False

    def record(self, *, reads: int = 0, writes: int = 0) -> None:
        self.rows_read += max(0, reads)
        self.rows_written += max(0, writes)
        self._check_thresholds()

    def _check_thresholds(self) -> None:
        if self.read_limit > 0:
            pct = self.rows_read / self.read_limit
            if pct >= 0.75 and not self._warned_read_75:
                logger.warning("RemoteStore quota warning: rows_read reached %.1f%% (%d/%d)", pct * 100, self.rows_read, self.read_limit)
                self._warned_read_75 = True
            elif pct >= 0.50 and not self._warned_read_50:
                logger.warning("RemoteStore quota warning: rows_read reached %.1f%% (%d/%d)", pct * 100, self.rows_read, self.read_limit)
                self._warned_read_50 = True
        if self.write_limit > 0:
            pct = self.rows_written / self.write_limit
            if pct >= 0.75 and not self._warned_write_75:
                logger.warning("RemoteStore quota warning: rows_written reached %.1f%% (%d/%d)", pct * 100, self.rows_written, self.write_limit)
                self._warned_write_75 = True
            elif pct >= 0.50 and not self._warned_write_50:
                logger.warning("RemoteStore quota warning: rows_written reached %.1f%% (%d/%d)", pct * 100, self.rows_written, self.write_limit)
                self._warned_write_50 = True

    def as_dict(self) -> dict[str, int]:
        return {"rows_read": self.rows_read, "rows_written": self.rows_written}


class RemoteStore(Protocol):
    """Storage abstraction enabling clean swaps between Turso, CockroachDB, or SQLite."""

    quota: QuotaTracker

    async def init_schema(self) -> None: ...

    async def upsert_companies_and_boards(
        self,
        companies: Sequence[CompanyRecord],
        boards: Sequence[BoardConfig],
    ) -> None: ...

    async def upsert_new_jobs(self, jobs: Sequence[JobSummary]) -> int: ...

    async def update_job_metadata(self, job_id: str, meta: MetadataDetail) -> None: ...

    async def close_jobs(self, job_ids: Sequence[str], *, closed_at: str) -> int: ...

    async def record_board_gc(self, board_id: str, *, last_job_count: int, gc_at: str) -> None: ...

    async def update_precomputed_counts(
        self,
        company_deltas: dict[str, int],
        *,
        total_open_delta: int,
        board_counts: dict[str, int] | None = None,
    ) -> None: ...

    async def prune_closed_jobs(self, *, older_than_iso: str) -> int: ...

    async def close(self) -> None: ...
