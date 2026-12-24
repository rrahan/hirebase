"""Tests for SQLite persistence, deduplication, checkpoints, and exports."""

import csv
import json
from pathlib import Path

from workday_discovery.models import DiscoveryCandidate, ValidationResult, ValidationStatus
from workday_discovery.parser import parse_workday_url
from workday_discovery.storage import DiscoveryStore


def test_upsert_merges_sources_and_preserves_mixed_case(tmp_path: Path) -> None:
    db_path = tmp_path / "workday.db"
    with DiscoveryStore(db_path) as store:
        p_lower = parse_workday_url("https://acme.wd5.myworkdayjobs.com/careers")
        p_mixed = parse_workday_url("https://acme.wd5.myworkdayjobs.com/Careers")
        assert p_lower is not None and p_mixed is not None

        ins, upd = store.upsert_candidates([DiscoveryCandidate(portal=p_lower, source="common_crawl")])
        assert (ins, upd) == (1, 0)

        ins2, upd2 = store.upsert_candidates(
            [DiscoveryCandidate(portal=p_mixed, source="careers_html", company_domain="acme.com", company_name="Acme")]
        )
        assert (ins2, upd2) == (0, 1)

        portals = store.get_portals_for_validation()
        assert len(portals) == 1
        rec = portals[0]
        assert rec.site_id == "Careers"
        assert rec.sources == ["careers_html", "common_crawl"]
        assert rec.company_domain == "acme.com"
        assert rec.company_name == "Acme"


def test_host_candidates_skips_already_discovered_hosts(tmp_path: Path) -> None:
    db_path = tmp_path / "workday.db"
    with DiscoveryStore(db_path) as store:
        p = parse_workday_url("https://known.wd5.myworkdayjobs.com/External")
        assert p is not None
        store.upsert_candidates([DiscoveryCandidate(portal=p, source="common_crawl")])

        added = store.upsert_host_candidates(
            [
                ("known.wd5.myworkdayjobs.com", "known", "wd5", "cc_host_graph"),
                ("u1.wd3.myworkdayjobs.com", "u1", "wd3", "cc_host_graph"),
                ("u2.wd3.myworkdayjobs.com", "u2", "wd3", "cc_host_graph"),
                ("u3.wd1.myworkdayjobs.com", "u3", "wd1", "cc_host_graph"),
            ]
        )
        assert added == 4
        unprobed = store.list_unprobed_hosts()
        # Round-robin across pods: wd1 first or wd3 first, never two same-pod back-to-back first
        assert len(unprobed) == 3
        assert unprobed[0][2] != unprobed[1][2]
        assert store.list_unprobed_hosts(limit=2) == unprobed[:2]

        store.mark_hosts_probed(["u1.wd3.myworkdayjobs.com", "u2.wd3.myworkdayjobs.com", "u3.wd1.myworkdayjobs.com"])
        assert store.list_unprobed_hosts() == []


def test_validation_stats_and_exports(tmp_path: Path) -> None:
    db_path = tmp_path / "workday.db"
    with DiscoveryStore(db_path) as store:
        p1 = parse_workday_url("https://one.wd1.myworkdayjobs.com/Jobs")
        p2 = parse_workday_url("https://two.wd5.myworkdayjobs.com/OldSite")
        assert p1 is not None and p2 is not None
        store.upsert_candidates(
            [
                DiscoveryCandidate(portal=p1, source="common_crawl"),
                DiscoveryCandidate(portal=p2, source="wayback"),
            ]
        )
        store.record_validation_results(
            [
                ValidationResult(portal_key=p1.portal_key, status=ValidationStatus.ACTIVE, http_status=200, job_count=42),
                ValidationResult(portal_key=p2.portal_key, status=ValidationStatus.INVALID, http_status=422, error="HTTP 422"),
            ]
        )

        stats = store.get_stats()
        assert stats["total_portals"] == 2
        assert stats["active_jobs_sum"] == 42
        assert stats["by_status"] == {"active": 1, "invalid": 1}

        json_out = tmp_path / "active.json"
        csv_out = tmp_path / "all.csv"
        jsonl_out = tmp_path / "all.jsonl"

        assert store.export_portals(json_out, fmt="json", only_active=True) == 1
        data = json.loads(json_out.read_text(encoding="utf-8"))
        assert len(data) == 1
        assert data[0]["tenant"] == "one"
        assert data[0]["job_count"] == 42

        assert store.export_portals(csv_out, fmt="csv", only_active=False) == 2
        with csv_out.open("r", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        assert len(rows) == 2

        assert store.export_portals(jsonl_out, fmt="jsonl", only_active=False) == 2
        assert len(jsonl_out.read_text(encoding="utf-8").splitlines()) == 2


def test_reprobe_unmatched_and_merge_from_db(tmp_path: Path) -> None:
    db_main = tmp_path / "main.db"
    db_sub = tmp_path / "sub.db"

    with DiscoveryStore(db_main) as main_store, DiscoveryStore(db_sub) as sub_store:
        main_store.upsert_host_candidates([("miss.wd5.myworkdayjobs.com", "miss", "wd5", "cc_host_graph")])
        main_store.mark_hosts_probed(["miss.wd5.myworkdayjobs.com"])
        assert main_store.list_unprobed_hosts() == []
        assert main_store.list_unprobed_hosts(include_probed=True) == [("miss.wd5.myworkdayjobs.com", "miss", "wd5")]

        p_sub = parse_workday_url("https://subco.wd3.myworkdayjobs.com/External")
        assert p_sub is not None
        sub_store.upsert_candidates([DiscoveryCandidate(portal=p_sub, source="careers_html", company_domain="subco.com")])
        sub_store.record_validation_results(
            [ValidationResult(portal_key=p_sub.portal_key, status=ValidationStatus.ACTIVE, http_status=200, job_count=17)]
        )
        sub_store.upsert_host_candidates([("extra.wd1.myworkdayjobs.com", "extra", "wd1", "cc_host_graph:old")])
        sub_store.set_checkpoint("sub:ckpt", {"done": True})

        merged = main_store.merge_from_db(db_sub)
        assert merged["portals_inserted"] == 1
        assert merged["hosts_added"] == 1
        assert merged["checkpoints_merged"] == 1
        stats = main_store.get_stats()
        assert stats["by_status"] == {"active": 1}
        assert stats["active_jobs_sum"] == 17
