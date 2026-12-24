"""Velocity-based scheduling intervals and hard per-cluster token buckets."""

from __future__ import annotations

import asyncio
import time

# Conservative starting defaults before the 48-72h GCP soak test locks final values.
DEFAULT_CLUSTER_BUDGETS_RPS: dict[str, float] = {
    "workday:wd1": 1.2,
    "workday:wd3": 1.2,
    "workday:wd5": 1.2,
    "default": 0.8,
}


def compute_poll_interval_seconds(
    ewma_posts_per_day: float,
    reported_total: int,
    *,
    saw_new_jobs: bool = False,
) -> float:
    """Compute next poll delay purely from observed posting velocity (not board size)."""
    if saw_new_jobs and ewma_posts_per_day >= 1.0:
        return 900.0  # 15 min: high-velocity board
    if ewma_posts_per_day >= 2.0:
        return 900.0  # 15 min
    if ewma_posts_per_day >= 0.14 or saw_new_jobs:
        return 3600.0  # 60 min: active (~1+/week) or just posted
    if reported_total == 0:
        return 64800.0  # 18h: dormant empty board (auto-promotes once jobs appear)
    return 18000.0  # 5h: slow board (<1 post/week)


class ClusterRateLimiter:
    """Enforces independent per-cluster RPS ceilings with head vs background (GC/detail) reservation."""

    def __init__(
        self,
        budgets_rps: dict[str, float] | None = None,
        *,
        background_share: float = 0.25,
    ) -> None:
        self.budgets_rps = dict(budgets_rps or DEFAULT_CLUSTER_BUDGETS_RPS)
        self.background_share = min(max(background_share, 0.1), 0.5)
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_call: dict[str, float] = {}

    def _rps_for(self, cluster_bucket: str, lane: str) -> float:
        base = self.budgets_rps.get(cluster_bucket, self.budgets_rps.get("default", 0.8))
        share = self.background_share if lane == "bg" else (1.0 - self.background_share)
        return max(0.05, base * share)

    async def wait(self, cluster_bucket: str, *, lane: str = "head") -> None:
        """Sleep if needed so `cluster_bucket` stays strictly under its lane RPS ceiling."""
        key = f"{cluster_bucket}:{lane}"
        min_interval = 1.0 / self._rps_for(cluster_bucket, lane)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            prev = self._last_call.get(key)
            if prev is not None:
                remaining = min_interval - (now - prev)
                if remaining > 0:
                    await asyncio.sleep(remaining)
            self._last_call[key] = time.monotonic()
