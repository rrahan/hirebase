"""Tests for Phase 0.5 soak-test metrics, outbound estimation, and Go/No-Go gate logic."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.soak_test import (
    PodMetrics,
    estimate_outbound_bytes,
    evaluate_go_no_go,
    load_portals_by_pod,
    percentile,
)


def test_percentile_and_pod_metrics() -> None:
    assert percentile([], 50) == 0.0
    assert percentile([10.0, 20.0, 30.0, 40.0], 50) == 25.0
    assert percentile([10.0, 20.0, 30.0, 40.0], 95) == 38.5

    m = PodMetrics()
    for _ in range(99):
        m.record("active", 200, 120.0, 1300)
    m.record("rate_limited", 429, 80.0, 1300)

    summary = m.to_summary(elapsed_s=50.0)
    assert summary["total_requests"] == 100
    assert summary["achieved_rps"] == 2.0
    assert summary["rate_429"] == 1
    assert summary["throttle_pct"] == 1.0
    assert summary["est_outbound_bytes"] == 130000


def test_evaluate_go_no_go_pass_and_hold() -> None:
    passing_reports = [
        {
            "target_rps": 1.0,
            "pods": {
                "wd1": {"total_requests": 100, "achieved_rps": 0.98, "throttle_pct": 0.0},
                "wd5": {"total_requests": 100, "achieved_rps": 0.99, "throttle_pct": 0.1},
            },
        },
        {
            "target_rps": 1.5,
            "pods": {
                "wd1": {"total_requests": 100, "achieved_rps": 1.45, "throttle_pct": 0.3},
                "wd5": {"total_requests": 100, "achieved_rps": 1.46, "throttle_pct": 1.2},
            },
        },
    ]
    verdict = evaluate_go_no_go(passing_reports, primary_pod="wd1", min_wd1_rps=1.2, max_throttle_pct=0.5)
    assert verdict["gate_passed"] is True
    assert verdict["max_safe_rps_by_pod"]["wd1"] == 1.45
    assert verdict["max_safe_rps_by_pod"]["wd5"] == 0.99

    failing_reports = [
        {
            "target_rps": 1.5,
            "pods": {"wd1": {"total_requests": 100, "achieved_rps": 1.5, "throttle_pct": 2.5}},
        }
    ]
    fail_verdict = evaluate_go_no_go(failing_reports, primary_pod="wd1", min_wd1_rps=1.2, max_throttle_pct=0.5)
    assert fail_verdict["gate_passed"] is False


def test_estimate_outbound_bytes_and_loader_dedup(tmp_path: Path) -> None:
    b = estimate_outbound_bytes("https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/Careers/jobs", "acme.wd1.myworkdayjobs.com")
    assert b > 1200

    p_json = tmp_path / "active.json"
    p_json.write_text(
        json.dumps(
            [
                {
                    "portal_key": "acme.wd1.myworkdayjobs.com|acme|careers",
                    "host": "acme.wd1.myworkdayjobs.com",
                    "tenant": "acme",
                    "site_id": "Careers",
                    "pod": "wd1",
                    "portal_type": "myworkdayjobs",
                    "cxs_url": "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/Careers/jobs",
                    "job_count": 40,
                },
                {
                    "portal_key": "wd1.myworkdaysite.com|acme|careers",
                    "host": "wd1.myworkdaysite.com",
                    "tenant": "acme",
                    "site_id": "Careers",
                    "pod": "wd1",
                    "portal_type": "myworkdaysite",
                    "cxs_url": "https://wd1.myworkdaysite.com/wday/cxs/acme/Careers/jobs",
                    "job_count": 40,
                },
            ]
        ),
        encoding="utf-8",
    )
    loaded = load_portals_by_pod(portals_json=p_json, db_path=None, pods=("wd1",))
    assert len(loaded["wd1"]) == 1
    assert loaded["wd1"][0]["host"] == "acme.wd1.myworkdayjobs.com"
