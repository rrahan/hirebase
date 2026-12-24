"""Local SQLite cache for zero-cloud-read diffing, EWMA velocity, and 2-strike GC."""

from aggregator.state.local_cache import BoardState, LocalCacheStore

__all__ = ["BoardState", "LocalCacheStore"]
