"""Lightweight local SQLite state cache stored on the GCP e2-micro scraper node.

Stores:
- ALL active `external_path` 16-byte SHA-256 hashes per board (eliminates false "new" jobs on top-20 eviction)
- Per-job `miss_count` locally (2-strike GC confirmation costs 0 remote Turso writes)
- Per-board EWMA posting velocity, poll/GC timestamps, and error/cooldown state
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aggregator.models import BoardConfig


def _now_ts(now: datetime | None = None) -> float:
    return (now or datetime.now(UTC)).timestamp()


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(slots=True)
class BoardState:
    """Mutable scheduling and metadata snapshot for one tracked board."""

    board: BoardConfig
    ewma_posts_per_day: float
    next_poll_at: float
    last_polled_at: float | None
    last_full_gc_at: float | None
    last_total: int
    consecutive_errors: int


class LocalCacheStore:
    """WAL-mode SQLite diff cache kept on the scraper VPS (~45-60 MB for 1.11M active paths)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA synchronous=NORMAL;")
        self.conn.execute("PRAGMA busy_timeout=5000;")
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS board_state (
                board_id            TEXT PRIMARY KEY,
                company_id          TEXT NOT NULL,
                company_name        TEXT NOT NULL,
                company_domain      TEXT,
                ats_type            TEXT NOT NULL,
                cluster_bucket      TEXT NOT NULL,
                host                TEXT NOT NULL,
                tenant              TEXT NOT NULL,
                site_id             TEXT NOT NULL,
                base_url            TEXT NOT NULL,
                config_json         TEXT NOT NULL,
                ewma_posts_per_day  REAL NOT NULL DEFAULT 0.0,
                next_poll_at        REAL NOT NULL DEFAULT 0.0,
                last_polled_at      REAL,
                last_full_gc_at     REAL,
                last_total          INTEGER NOT NULL DEFAULT 0,
                consecutive_errors  INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_board_state_due ON board_state(next_poll_at);
            CREATE INDEX IF NOT EXISTS idx_board_state_cluster ON board_state(cluster_bucket, next_poll_at);
            CREATE INDEX IF NOT EXISTS idx_board_state_gc ON board_state(last_full_gc_at);

            -- Stores ALL active external_path hashes per board (never just top 20)
            CREATE TABLE IF NOT EXISTS known_jobs (
                board_id    TEXT NOT NULL,
                path_hash   BLOB NOT NULL,
                job_id      TEXT NOT NULL,
                miss_count  INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (board_id, path_hash)
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS cluster_cooldown (
                cluster_bucket  TEXT PRIMARY KEY,
                cooldown_until  REAL NOT NULL DEFAULT 0.0,
                hit_429_count   INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS local_meta (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        # Non-destructive schema migrations for existing local_cache.db files
        kj_cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(known_jobs)").fetchall()}
        if "in_remote" not in kj_cols:
            self.conn.execute("ALTER TABLE known_jobs ADD COLUMN in_remote INTEGER NOT NULL DEFAULT 1")
        bs_cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(board_state)").fetchall()}
        if "needs_fast_forward" not in bs_cols:
            self.conn.execute("ALTER TABLE board_state ADD COLUMN needs_fast_forward INTEGER NOT NULL DEFAULT 0")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> LocalCacheStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def seed_boards(self, boards: Iterable[BoardConfig], *, initial_poll_at: float = 0.0) -> int:
        """Insert or refresh board definitions without clobbering EWMA velocity or GC history."""
        inserted = 0
        with self.conn:
            for b in boards:
                cur = self.conn.execute(
                    """
                    INSERT INTO board_state (
                        board_id, company_id, company_name, company_domain, ats_type, cluster_bucket,
                        host, tenant, site_id, base_url, config_json, next_poll_at, last_total
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(board_id) DO UPDATE SET
                        company_name = excluded.company_name,
                        company_domain = COALESCE(excluded.company_domain, board_state.company_domain),
                        cluster_bucket = excluded.cluster_bucket,
                        host = excluded.host,
                        base_url = excluded.base_url,
                        config_json = excluded.config_json
                    """,
                    (
                        b.id,
                        b.company_id,
                        b.company_name,
                        b.company_domain,
                        b.ats_type,
                        b.cluster_bucket,
                        b.host,
                        b.tenant,
                        b.site_id,
                        b.base_url,
                        json.dumps(b.config),
                        initial_poll_at,
                        b.job_count_hint,
                    ),
                )
                if cur.rowcount == 1:
                    inserted += 1
        return inserted

    def list_all_boards(self) -> list[BoardState]:
        rows = self.conn.execute("SELECT * FROM board_state ORDER BY cluster_bucket, board_id").fetchall()
        return [self._row_to_state(r) for r in rows]

    def list_due_boards(self, *, now: float | None = None, limit: int = 50) -> list[BoardState]:
        """Return boards due for head-polling whose cluster is not in cooldown, round-robin by cluster."""
        ts = _now_ts() if now is None else now
        rows = self.conn.execute(
            """
            SELECT bs.*
            FROM board_state bs
            LEFT JOIN cluster_cooldown cc ON cc.cluster_bucket = bs.cluster_bucket
            WHERE bs.next_poll_at <= ?
              AND COALESCE(cc.cooldown_until, 0.0) <= ?
            ORDER BY bs.next_poll_at ASC
            LIMIT ?
            """,
            (ts, ts, max(limit * 4, 200)),
        ).fetchall()

        buckets: dict[str, list[BoardState]] = {}
        for r in rows:
            st = self._row_to_state(r)
            buckets.setdefault(st.board.cluster_bucket, []).append(st)

        interleaved: list[BoardState] = []
        active = list(buckets.values())
        idx = 0
        while active and len(interleaved) < limit:
            nxt = []
            for lst in active:
                if idx < len(lst) and len(interleaved) < limit:
                    interleaved.append(lst[idx])
                    if idx + 1 < len(lst):
                        nxt.append(lst)
            active = nxt
            idx += 1
        return interleaved

    def list_boards_due_for_gc(self, *, older_than_s: float = 86400.0, limit: int = 20, now: float | None = None) -> list[BoardState]:
        """Return >20-job boards oldest-GC-first that are not in cluster cooldown."""
        ts = _now_ts() if now is None else now
        cutoff = ts - older_than_s
        rows = self.conn.execute(
            """
            SELECT bs.*
            FROM board_state bs
            LEFT JOIN cluster_cooldown cc ON cc.cluster_bucket = bs.cluster_bucket
            WHERE bs.last_total > 20
              AND COALESCE(bs.last_full_gc_at, 0.0) <= ?
              AND COALESCE(cc.cooldown_until, 0.0) <= ?
            ORDER BY COALESCE(bs.last_full_gc_at, 0.0) ASC
            LIMIT ?
            """,
            (cutoff, ts, limit),
        ).fetchall()
        return [self._row_to_state(r) for r in rows]

    def get_known_hashes(self, board_id: str) -> set[bytes]:
        """Load every known active 16-byte external_path hash for a board."""
        rows = self.conn.execute("SELECT path_hash FROM known_jobs WHERE board_id = ?", (board_id,)).fetchall()
        return {bytes(r["path_hash"]) for r in rows}

    def add_known_jobs(self, board_id: str, pairs: Iterable[tuple[bytes, str]], *, in_remote: bool = True) -> None:
        """Register newly seen active jobs locally with miss_count=0.

        Pass `in_remote=False` during post-cap month-rollover fast-forward so skipped
        paused-window jobs suppress future backfill without polluting GC closure counts.
        """
        flag = 1 if in_remote else 0
        with self.conn:
            self.conn.executemany(
                """
                INSERT INTO known_jobs (board_id, path_hash, job_id, miss_count, in_remote)
                VALUES (?, ?, ?, 0, ?)
                ON CONFLICT(board_id, path_hash) DO UPDATE SET
                    miss_count = 0,
                    in_remote = CASE WHEN excluded.in_remote = 1 THEN 1 ELSE known_jobs.in_remote END
                """,
                ((board_id, h, jid, flag) for h, jid in pairs),
            )

    def apply_clean_gc_sweep(
        self,
        board_id: str,
        present_hashes: set[bytes],
        *,
        miss_threshold: int = 2,
        now: float | None = None,
    ) -> list[str]:
        """Apply 2-strike closure logic locally; return job_ids newly confirmed closed.

        - Present hashes: reset miss_count to 0 (only writes rows where miss_count > 0).
        - Missing hashes: increment miss_count locally; delete & return when miss_count >= miss_threshold.
        """
        ts = _now_ts() if now is None else now
        rows = self.conn.execute(
            "SELECT path_hash, job_id, miss_count, in_remote FROM known_jobs WHERE board_id = ?",
            (board_id,),
        ).fetchall()

        reset_hashes: list[tuple[str, bytes]] = []
        inc_updates: list[tuple[int, str, bytes]] = []
        closed_deletes: list[tuple[str, bytes]] = []
        closed_job_ids: list[str] = []

        for r in rows:
            ph = bytes(r["path_hash"])
            mc = int(r["miss_count"])
            if ph in present_hashes:
                if mc > 0:
                    reset_hashes.append((board_id, ph))
            else:
                new_mc = mc + 1
                if new_mc >= miss_threshold:
                    closed_deletes.append((board_id, ph))
                    if int(r["in_remote"]) == 1:
                        closed_job_ids.append(str(r["job_id"]))
                else:
                    inc_updates.append((new_mc, board_id, ph))

        with self.conn:
            if reset_hashes:
                self.conn.executemany(
                    "UPDATE known_jobs SET miss_count = 0 WHERE board_id = ? AND path_hash = ?",
                    reset_hashes,
                )
            if inc_updates:
                self.conn.executemany(
                    "UPDATE known_jobs SET miss_count = ? WHERE board_id = ? AND path_hash = ?",
                    inc_updates,
                )
            if closed_deletes:
                self.conn.executemany(
                    "DELETE FROM known_jobs WHERE board_id = ? AND path_hash = ?",
                    closed_deletes,
                )
            self.conn.execute("UPDATE board_state SET last_full_gc_at = ? WHERE board_id = ?", (ts, board_id))

        return closed_job_ids

    def update_board_after_poll(
        self,
        board_id: str,
        *,
        new_jobs_count: int,
        reported_total: int,
        next_poll_at: float,
        ewma_alpha: float = 0.3,
        now: float | None = None,
    ) -> float:
        """Update board EWMA posting velocity (jobs/day) and schedule next poll."""
        ts = _now_ts() if now is None else now
        row = self.conn.execute(
            "SELECT ewma_posts_per_day, last_polled_at FROM board_state WHERE board_id = ?",
            (board_id,),
        ).fetchone()
        prev_ewma = float(row["ewma_posts_per_day"]) if row else 0.0
        prev_poll = float(row["last_polled_at"]) if row and row["last_polled_at"] is not None else None

        if prev_poll is not None and ts > prev_poll:
            elapsed_days = max((ts - prev_poll) / 86400.0, 1.0 / 288.0)  # floor at 5m
            sample_rate = new_jobs_count / elapsed_days
            new_ewma = ewma_alpha * sample_rate + (1.0 - ewma_alpha) * prev_ewma
        else:
            new_ewma = prev_ewma

        with self.conn:
            self.conn.execute(
                """
                UPDATE board_state
                SET ewma_posts_per_day = ?,
                    last_polled_at = ?,
                    next_poll_at = ?,
                    last_total = ?,
                    consecutive_errors = 0
                WHERE board_id = ?
                """,
                (new_ewma, ts, next_poll_at, reported_total, board_id),
            )
        return new_ewma

    def record_board_error(self, board_id: str, *, backoff_seconds: float, now: float | None = None) -> None:
        ts = _now_ts() if now is None else now
        with self.conn:
            self.conn.execute(
                """
                UPDATE board_state
                SET consecutive_errors = consecutive_errors + 1,
                    next_poll_at = ?
                WHERE board_id = ?
                """,
                (ts + backoff_seconds, board_id),
            )

    def set_cluster_cooldown(self, cluster_bucket: str, *, base_seconds: float = 30.0, max_seconds: float = 600.0, now: float | None = None) -> float:
        """Apply exponential cooldown to a rate-limited or maintenance-affected cluster."""
        ts = _now_ts() if now is None else now
        row = self.conn.execute(
            "SELECT hit_429_count FROM cluster_cooldown WHERE cluster_bucket = ?",
            (cluster_bucket,),
        ).fetchone()
        hits = (int(row["hit_429_count"]) if row else 0) + 1
        delay = min(base_seconds * (2 ** (hits - 1)), max_seconds)
        until = ts + delay
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO cluster_cooldown (cluster_bucket, cooldown_until, hit_429_count)
                VALUES (?, ?, ?)
                ON CONFLICT(cluster_bucket) DO UPDATE SET
                    cooldown_until = excluded.cooldown_until,
                    hit_429_count = excluded.hit_429_count
                """,
                (cluster_bucket, until, hits),
            )
        return until

    def clear_cluster_cooldown(self, cluster_bucket: str) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE cluster_cooldown SET hit_429_count = 0, cooldown_until = 0.0 WHERE cluster_bucket = ?",
                (cluster_bucket,),
            )

    def is_bootstrap_complete(self) -> bool:
        row = self.conn.execute("SELECT value FROM local_meta WHERE key = 'bootstrap_completed_at'").fetchone()
        return row is not None

    def mark_bootstrap_complete(self, now: datetime | None = None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO local_meta (key, value) VALUES ('bootstrap_completed_at', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_now_iso(now),),
            )

    def get_monthly_writes(self, month_key: str) -> int:
        row = self.conn.execute("SELECT value FROM local_meta WHERE key = ?", (f"monthly_writes:{month_key}",)).fetchone()
        return int(row["value"]) if row else 0

    def record_monthly_writes(self, month_key: str, delta: int) -> int:
        if delta <= 0:
            return self.get_monthly_writes(month_key)
        current = self.get_monthly_writes(month_key)
        updated = current + delta
        with self.conn:
            self.conn.execute(
                "INSERT INTO local_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (f"monthly_writes:{month_key}", str(updated)),
            )
        return updated

    def set_monthly_writes(self, month_key: str, value: int) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO local_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (f"monthly_writes:{month_key}", str(max(0, value))),
            )

    def get_paused_month(self) -> str | None:
        row = self.conn.execute("SELECT value FROM local_meta WHERE key = 'writes_paused_month'").fetchone()
        return str(row["value"]) if row and row["value"] else None

    def set_paused_month(self, month_key: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO local_meta (key, value) VALUES ('writes_paused_month', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (month_key,),
            )

    def clear_paused_month(self) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM local_meta WHERE key = 'writes_paused_month'")

    def mark_all_boards_fast_forward(self) -> None:
        """Flag all boards to absorb paused-window postings locally without backfilling Turso."""
        with self.conn:
            self.conn.execute("UPDATE board_state SET needs_fast_forward = 1")

    def clear_board_fast_forward(self, board_id: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE board_state SET needs_fast_forward = 0 WHERE board_id = ?", (board_id,))

    def board_needs_fast_forward(self, board_id: str) -> bool:
        row = self.conn.execute("SELECT needs_fast_forward FROM board_state WHERE board_id = ?", (board_id,)).fetchone()
        return bool(row and int(row["needs_fast_forward"]) == 1)

    def get_stats(self) -> dict[str, int]:
        boards = self.conn.execute("SELECT COUNT(*) FROM board_state").fetchone()[0]
        known_jobs = self.conn.execute("SELECT COUNT(*) FROM known_jobs").fetchone()[0]
        pending_misses = self.conn.execute("SELECT COUNT(*) FROM known_jobs WHERE miss_count > 0").fetchone()[0]
        return {
            "boards_total": int(boards),
            "known_active_jobs": int(known_jobs),
            "jobs_with_pending_miss": int(pending_misses),
        }

    @staticmethod
    def _row_to_state(row: sqlite3.Row) -> BoardState:
        board = BoardConfig(
            id=row["board_id"],
            company_id=row["company_id"],
            company_name=row["company_name"],
            company_domain=row["company_domain"],
            ats_type=row["ats_type"],
            cluster_bucket=row["cluster_bucket"],
            host=row["host"],
            tenant=row["tenant"],
            site_id=row["site_id"],
            base_url=row["base_url"],
            config=json.loads(row["config_json"]),
            job_count_hint=int(row["last_total"]),
        )
        return BoardState(
            board=board,
            ewma_posts_per_day=float(row["ewma_posts_per_day"]),
            next_poll_at=float(row["next_poll_at"]),
            last_polled_at=float(row["last_polled_at"]) if row["last_polled_at"] is not None else None,
            last_full_gc_at=float(row["last_full_gc_at"]) if row["last_full_gc_at"] is not None else None,
            last_total=int(row["last_total"]),
            consecutive_errors=int(row["consecutive_errors"]),
        )
