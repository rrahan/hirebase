"""Shared async HTTP helpers with per-key pacing and exponential backoff."""

from __future__ import annotations

import asyncio
import random
import time

import httpx

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class KeyedRateLimiter:
    """Enforces a minimum interval between requests sharing the same bucket key."""

    def __init__(self, min_interval: float) -> None:
        self.min_interval = min_interval
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_call: dict[str, float] = {}

    async def wait(self, key: str = "default") -> None:
        """Sleep if needed so consecutive requests in the bucket respect min_interval."""
        if self.min_interval <= 0:
            return
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            prev = self._last_call.get(key)
            if prev is not None:
                remaining = self.min_interval - (now - prev)
                if remaining > 0:
                    await asyncio.sleep(remaining)
            self._last_call[key] = time.monotonic()


async def fetch_text_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    limiter: KeyedRateLimiter | None = None,
    limit_key: str = "default",
    max_attempts: int = 5,
    base_backoff: float = 2.0,
    headers: dict[str, str] | None = None,
    retry_statuses: frozenset[int] = RETRYABLE_STATUS_CODES,
) -> httpx.Response:
    """GET a URL with rate limiting and jittered exponential backoff on transient failures."""
    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        if limiter is not None:
            await limiter.wait(limit_key)
        try:
            resp = await client.get(url, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt == max_attempts - 1:
                raise
            delay = base_backoff * (2**attempt) + random.uniform(0.1, 0.8)
            await asyncio.sleep(delay)
            continue

        if resp.status_code in retry_statuses and attempt < max_attempts - 1:
            retry_after = resp.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                delay = float(retry_after)
            else:
                delay = base_backoff * (2**attempt) + random.uniform(0.2, 1.0)
            await asyncio.sleep(delay)
            continue

        return resp

    assert last_exc is not None
    raise last_exc
