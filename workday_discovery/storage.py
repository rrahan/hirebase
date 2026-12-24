"""SQLite persistence layer for discovered Workday portals, host leads, and checkpoints."""

from __future__ import annotations

import csv
import json
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from workday_discovery.models import DiscoveryCandidate, PortalRecord, ValidationResult, ValidationStatus


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _prefer_mixed_case(existing: str, incoming: str) -> str:
    if existing == existing.lower() and incoming != incoming.lower():
        return incoming
    return existing


class DiscoveryStore:
    """Resumable SQLite storage for Workday portals, host-only leads, and checkpoints."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA busy_timeout=5000;")
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS portals (
                portal_key TEXT PRIMARY KEY,
                host TEXT NOT NULL,
                tenant TEXT NOT NULL,
                site_id TEXT NOT NULL,
                pod TEXT,
                portal_type TEXT NOT NULL,
                base_url TEXT NOT NULL,
                cxs_url TEXT NOT NULL,
                sample_url TEXT,
                company_domain TEXT,
                company_name TEXT,
                sources TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                validation_status TEXT NOT NULL DEFAULT 'unverified',
                job_count INTEGER,
                http_status INTEGER,
                last_error TEXT,
                validated_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_portals_status ON portals(validation_status);
            CREATE INDEX IF NOT EXISTS idx_portals_host ON portals(host);
            CREATE INDEX IF NOT EXISTS idx_portals_tenant ON portals(tenant);

            CREATE TABLE IF NOT EXISTS host_candidates (
                host TEXT PRIMARY KEY,
                tenant TEXT NOT NULL,
                pod TEXT,
                sources TEXT NOT NULL,
                probed INTEGER NOT NULL DEFAULT 0,
                discovered_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS checkpoints (
                source_key TEXT PRIMARY KEY,
                state_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self.conn.close()

    def __enter__(self) -> DiscoveryStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def upsert_candidates(self, candidates: Iterable[DiscoveryCandidate]) -> tuple[int, int]:
        """Insert or merge discovered portal candidates; return (inserted, updated)."""
        now = _utc_now()
        inserted = 0
        updated = 0
        # Deduplicate within the incoming batch first so repeated URLs on one page only touch SQLite once
        merged_batch: dict[str, tuple[DiscoveryCandidate, set[str]]] = {}
        for cand in candidates:
            key = cand.portal.portal_key
            if key not in merged_batch:
                merged_batch[key] = (cand, {cand.source})
            else:
                prev, srcs = merged_batch[key]
                srcs.add(cand.source)
                if prev.company_domain is None and cand.company_domain:
                    prev.company_domain = cand.company_domain
                if prev.company_name is None and cand.company_name:
                    prev.company_name = cand.company_name

        with self.conn:
            for key, (cand, new_sources) in merged_batch.items():
                p = cand.portal
                row = self.conn.execute(
                    "SELECT site_id, portal_type, base_url, cxs_url, sample_url, company_domain, company_name, sources "
                    "FROM portals WHERE portal_key = ?",
                    (key,),
                ).fetchone()

                if row is None:
                    self.conn.execute(
                        """
                        INSERT INTO portals (
                            portal_key, host, tenant, site_id, pod, portal_type,
                            base_url, cxs_url, sample_url, company_domain, company_name,
                            sources, first_seen_at, last_seen_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            key,
                            p.host,
                            p.tenant,
                            p.site_id,
                            p.pod,
                            p.portal_type,
                            p.base_url,
                            p.cxs_url,
                            p.sample_url,
                            cand.company_domain,
                            cand.company_name,
                            json.dumps(sorted(new_sources)),
                            now,
                            now,
                        ),
                    )
                    inserted += 1
                else:
                    existing_sources = set(json.loads(row["sources"]))
                    combined_sources = sorted(existing_sources | new_sources)
                    chosen_site = _prefer_mixed_case(row["site_id"], p.site_id)
                    if chosen_site != row["site_id"]:
                        base_url = p.base_url
                        cxs_url = p.cxs_url
                    else:
                        base_url = row["base_url"]
                        cxs_url = row["cxs_url"]

                    self.conn.execute(
                        """
                        UPDATE portals
                        SET site_id = ?,
                            base_url = ?,
                            cxs_url = ?,
                            sample_url = COALESCE(sample_url, ?),
                            company_domain = COALESCE(company_domain, ?),
                            company_name = COALESCE(company_name, ?),
                            sources = ?,
                            last_seen_at = ?
                        WHERE portal_key = ?
                        """,
                        (
                            chosen_site,
                            base_url,
                            cxs_url,
                            p.sample_url,
                            cand.company_domain,
                            cand.company_name,
                            json.dumps(combined_sources),
                            now,
                            key,
                        ),
                    )
                    updated += 1
        return inserted, updated

    def upsert_host_candidates(self, hosts: Iterable[tuple[str, str, str | None, str]]) -> int:
        """Store host-only leads (host, tenant, pod, source) for later site_id probing."""
        now = _utc_now()
        added = 0
        with self.conn:
            for host, tenant, pod, source in hosts:
                row = self.conn.execute(
                    "SELECT sources FROM host_candidates WHERE host = ?", (host,)
                ).fetchone()
                if row is None:
                    self.conn.execute(
                        "INSERT INTO host_candidates (host, tenant, pod, sources, discovered_at) VALUES (?, ?, ?, ?, ?)",
                        (host, tenant, pod, json.dumps([source]), now),
                    )
                    added += 1
                else:
                    merged = sorted(set(json.loads(row["sources"])) | {source})
                    self.conn.execute(
                        "UPDATE host_candidates SET sources = ? WHERE host = ?",
                        (json.dumps(merged), host),
                    )
        return added

    def list_unprobed_hosts(self, limit: int | None = None, *, include_probed: bool = False) -> list[tuple[str, str, str | None]]:
        """Return host_candidates without portals, interleaved round-robin across pods."""
        probed_clause = "" if include_probed else "hc.probed = 0 AND "
        sql = f"""
            SELECT hc.host, hc.tenant, hc.pod
            FROM host_candidates hc
            WHERE {probed_clause}NOT EXISTS (SELECT 1 FROM portals p WHERE p.host = hc.host)
            ORDER BY hc.host
        """
        rows = self.conn.execute(sql).fetchall()

        # Round-robin by pod so concurrent host-probe workers hit different clusters in parallel
        buckets: dict[str, list[tuple[str, str, str | None]]] = {}
        for r in rows:
            pod_key = r["pod"] or "none"
            buckets.setdefault(pod_key, []).append((r["host"], r["tenant"], r["pod"]))

        interleaved: list[tuple[str, str, str | None]] = []
        bucket_lists = list(buckets.values())
        idx = 0
        while bucket_lists:
            next_round = []
            for bl in bucket_lists:
                if idx < len(bl):
                    interleaved.append(bl[idx])
                    if idx + 1 < len(bl):
                        next_round.append(bl)
            bucket_lists = next_round
            idx += 1

        return interleaved[:limit] if limit is not None else interleaved

    def mark_hosts_probed(self, hosts: Iterable[str]) -> None:
        """Mark host_candidates as probed so repeat runs skip already-tested hosts."""
        with self.conn:
            for host in hosts:
                self.conn.execute("UPDATE host_candidates SET probed = 1 WHERE host = ?", (host,))

    def merge_from_db(self, other_db_path: str | Path) -> dict[str, int]:
        """Merge portals, validation states, host_candidates, and checkpoints from another SQLite DB."""
        from workday_discovery.models import ParsedPortal

        summary = {"portals_inserted": 0, "portals_updated": 0, "hosts_added": 0, "checkpoints_merged": 0}
        with sqlite3.connect(str(other_db_path), timeout=30.0) as src_conn:
            src_conn.row_factory = sqlite3.Row
            p_rows = src_conn.execute("SELECT * FROM portals").fetchall()
            cands: list[DiscoveryCandidate] = []
            val_results: list[ValidationResult] = []

            existing_statuses = {
                r["portal_key"]: r["validation_status"]
                for r in self.conn.execute("SELECT portal_key, validation_status FROM portals").fetchall()
            }

            for r in p_rows:
                portal = ParsedPortal(
                    host=r["host"],
                    tenant=r["tenant"],
                    site_id=r["site_id"],
                    portal_type=r["portal_type"],
                    pod=r["pod"],
                    base_url=r["base_url"],
                    cxs_url=r["cxs_url"],
                    sample_url=r["sample_url"] or r["base_url"],
                )
                for src in json.loads(r["sources"]):
                    cands.append(
                        DiscoveryCandidate(
                            portal=portal,
                            source=src,
                            company_domain=r["company_domain"],
                            company_name=r["company_name"],
                        )
                    )
                src_status = r["validation_status"]
                if src_status != ValidationStatus.UNVERIFIED.value:
                    cur_status = existing_statuses.get(r["portal_key"], ValidationStatus.UNVERIFIED.value)
                    if cur_status in (
                        ValidationStatus.UNVERIFIED.value,
                        ValidationStatus.MAINTENANCE.value,
                        ValidationStatus.RATE_LIMITED.value,
                        ValidationStatus.ERROR.value,
                    ):
                        val_results.append(
                            ValidationResult(
                                portal_key=r["portal_key"],
                                status=ValidationStatus(src_status),
                                http_status=r["http_status"],
                                job_count=r["job_count"],
                                error=r["last_error"],
                            )
                        )

            if cands:
                ins, upd = self.upsert_candidates(cands)
                summary["portals_inserted"] = ins
                summary["portals_updated"] = upd
            if val_results:
                self.record_validation_results(val_results)

            h_rows = src_conn.execute("SELECT host, tenant, pod, sources, probed FROM host_candidates").fetchall()
            host_tuples: list[tuple[str, str, str | None, str]] = []
            probed_in_src: list[str] = []
            for h in h_rows:
                for src in json.loads(h["sources"]):
                    host_tuples.append((h["host"], h["tenant"], h["pod"], src))
                if h["probed"]:
                    probed_in_src.append(h["host"])
            if host_tuples:
                summary["hosts_added"] = self.upsert_host_candidates(host_tuples)
            if probed_in_src:
                self.mark_hosts_probed(probed_in_src)

            c_rows = src_conn.execute("SELECT source_key, state_json FROM checkpoints").fetchall()
            for c in c_rows:
                if self.get_checkpoint(c["source_key"]) is None:
                    self.set_checkpoint(c["source_key"], json.loads(c["state_json"]))
                    summary["checkpoints_merged"] += 1

        return summary

    def get_checkpoint(self, source_key: str) -> dict | None:
        """Load JSON checkpoint state for a source shard."""
        row = self.conn.execute(
            "SELECT state_json FROM checkpoints WHERE source_key = ?", (source_key,)
        ).fetchone()
        return json.loads(row["state_json"]) if row else None

    def set_checkpoint(self, source_key: str, state: dict) -> None:
        """Persist JSON checkpoint state for a source shard."""
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO checkpoints (source_key, state_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(source_key) DO UPDATE SET
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (source_key, json.dumps(state), _utc_now()),
            )

    def get_portals_for_validation(
        self,
        *,
        statuses: tuple[str, ...] = (
            ValidationStatus.UNVERIFIED.value,
            ValidationStatus.MAINTENANCE.value,
            ValidationStatus.RATE_LIMITED.value,
            ValidationStatus.ERROR.value,
        ),
        limit: int | None = None,
    ) -> list[PortalRecord]:
        """Fetch portals eligible for live CXS verification."""
        placeholders = ",".join("?" for _ in statuses)
        sql = f"SELECT * FROM portals WHERE validation_status IN ({placeholders}) ORDER BY host, site_id"
        params: list[object] = list(statuses)
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()
        return [self._row_to_record(r) for r in rows]

    def record_validation_results(self, results: Iterable[ValidationResult]) -> None:
        """Persist validation outcomes for probed portals."""
        now = _utc_now()
        with self.conn:
            for res in results:
                self.conn.execute(
                    """
                    UPDATE portals
                    SET validation_status = ?,
                        http_status = ?,
                        job_count = COALESCE(?, job_count),
                        last_error = ?,
                        validated_at = ?
                    WHERE portal_key = ?
                    """,
                    (
                        res.status.value,
                        res.http_status,
                        res.job_count,
                        res.error,
                        now,
                        res.portal_key,
                    ),
                )

    def export_portals(
        self,
        output_path: str | Path,
        *,
        fmt: str = "json",
        only_active: bool = False,
    ) -> int:
        """Export stored portals to JSON, JSONL, or CSV; returns exported row count."""
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        where = "WHERE validation_status = 'active'" if only_active else ""
        rows = self.conn.execute(
            f"SELECT * FROM portals {where} ORDER BY COALESCE(job_count, 0) DESC, host, site_id"
        ).fetchall()
        records = [self._row_to_dict(r) for r in rows]

        fmt_lower = fmt.lower()
        if fmt_lower == "json":
            out.write_text(json.dumps(records, indent=2), encoding="utf-8")
        elif fmt_lower == "jsonl":
            with out.open("w", encoding="utf-8") as fh:
                for rec in records:
                    fh.write(json.dumps(rec) + "\n")
        elif fmt_lower == "csv":
            fieldnames = [
                "portal_key",
                "host",
                "tenant",
                "site_id",
                "pod",
                "portal_type",
                "base_url",
                "cxs_url",
                "sample_url",
                "company_domain",
                "company_name",
                "sources",
                "validation_status",
                "job_count",
                "http_status",
                "last_error",
                "first_seen_at",
                "last_seen_at",
                "validated_at",
            ]
            with out.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=fieldnames)
                writer.writeheader()
                for rec in records:
                    row_copy = dict(rec)
                    row_copy["sources"] = ",".join(rec["sources"])
                    writer.writerow(row_copy)
        else:
            raise ValueError(f"Unsupported export format: {fmt}")

        return len(records)

    def get_stats(self) -> dict:
        """Return aggregate counts by validation status, portal type, source, and host leads."""
        total = self.conn.execute("SELECT COUNT(*) FROM portals").fetchone()[0]
        hosts_total = self.conn.execute("SELECT COUNT(*) FROM host_candidates").fetchone()[0]
        hosts_unprobed = self.conn.execute("SELECT COUNT(*) FROM host_candidates WHERE probed = 0").fetchone()[0]

        by_status = {
            r["validation_status"]: r["cnt"]
            for r in self.conn.execute(
                "SELECT validation_status, COUNT(*) AS cnt FROM portals GROUP BY validation_status"
            ).fetchall()
        }
        by_type = {
            r["portal_type"]: r["cnt"]
            for r in self.conn.execute(
                "SELECT portal_type, COUNT(*) AS cnt FROM portals GROUP BY portal_type"
            ).fetchall()
        }
        by_source: dict[str, int] = {}
        for r in self.conn.execute("SELECT sources FROM portals").fetchall():
            for src in json.loads(r["sources"]):
                by_source[src] = by_source.get(src, 0) + 1

        total_jobs = self.conn.execute(
            "SELECT COALESCE(SUM(job_count), 0) FROM portals WHERE validation_status = 'active'"
        ).fetchone()[0]

        return {
            "total_portals": total,
            "active_jobs_sum": total_jobs,
            "by_status": by_status,
            "by_type": by_type,
            "by_source": dict(sorted(by_source.items())),
            "host_candidates_total": hosts_total,
            "host_candidates_unprobed": hosts_unprobed,
        }

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> PortalRecord:
        return PortalRecord(
            portal_key=row["portal_key"],
            host=row["host"],
            tenant=row["tenant"],
            site_id=row["site_id"],
            pod=row["pod"],
            portal_type=row["portal_type"],
            base_url=row["base_url"],
            cxs_url=row["cxs_url"],
            sample_url=row["sample_url"],
            company_domain=row["company_domain"],
            company_name=row["company_name"],
            sources=json.loads(row["sources"]),
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
            validation_status=row["validation_status"],
            job_count=row["job_count"],
            http_status=row["http_status"],
            last_error=row["last_error"],
            validated_at=row["validated_at"],
        )

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["sources"] = json.loads(d["sources"])
        return d
