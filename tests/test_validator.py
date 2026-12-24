"""Tests for CXS response classification, validation, and host probing."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from workday_discovery.models import DiscoveryCandidate, ValidationStatus
from workday_discovery.parser import parse_workday_url
from workday_discovery.storage import DiscoveryStore
from workday_discovery.validator import classify_cxs_response, probe_host_candidates, validate_portals


def test_classify_cxs_responses() -> None:
    active = classify_cxs_response(200, {}, json.dumps({"total": 125, "jobPostings": []}), "k1")
    assert active.status == ValidationStatus.ACTIVE
    assert active.job_count == 125

    maint_303 = classify_cxs_response(303, {"Location": "https://community.workday.com/maintenance-page"}, "", "k2")
    assert maint_303.status == ValidationStatus.MAINTENANCE

    maint_outage = classify_cxs_response(302, {"Location": "https://www.myworkday.com/wday/drs/outage?t=3m"}, "", "k3")
    assert maint_outage.status == ValidationStatus.MAINTENANCE

    maint_503 = classify_cxs_response(503, {}, "", "k4")
    assert maint_503.status == ValidationStatus.MAINTENANCE

    rate_limited = classify_cxs_response(429, {}, "rate limited", "k5")
    assert rate_limited.status == ValidationStatus.RATE_LIMITED

    invalid_422 = classify_cxs_response(422, {}, '{"errorCode":"HTTP_422"}', "k6")
    assert invalid_422.status == ValidationStatus.INVALID

    invalid_html = classify_cxs_response(200, {}, "<!DOCTYPE html><html></html>", "k7")
    assert invalid_html.status == ValidationStatus.INVALID


class _FakeCxsClient:
    def __init__(self, responses: dict[str, list[tuple[int, dict[str, str], str]]]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    async def __aenter__(self) -> _FakeCxsClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def post_jobs(self, cxs_url: str, *, origin_host: str) -> tuple[int, dict[str, str], str]:
        self.calls.append(cxs_url)
        queue = self.responses[cxs_url]
        return queue.pop(0) if len(queue) > 1 else queue[0]


def test_validate_portals_persists_active_and_maintenance(tmp_path: Path) -> None:
    p1 = parse_workday_url("https://reddyice.myworkdayjobs.com/ReddyIceExternal")
    p2 = parse_workday_url("https://3m.wd1.myworkdayjobs.com/en-US/Search")
    assert p1 is not None and p2 is not None

    fake = _FakeCxsClient(
        {
            p1.cxs_url: [(200, {}, json.dumps({"total": 60, "jobPostings": []}))],
            p2.cxs_url: [(303, {"Location": "https://community.workday.com/maintenance-page"}, "")],
        }
    )

    with DiscoveryStore(tmp_path / "val.db") as store, patch(
        "workday_discovery.validator.CxsClient", return_value=fake
    ):
        store.upsert_candidates(
            [
                DiscoveryCandidate(portal=p1, source="common_crawl"),
                DiscoveryCandidate(portal=p2, source="common_crawl"),
            ]
        )
        counts = asyncio.run(validate_portals(store, per_pod_delay=0.0, concurrency=2))
        assert counts == {"active": 1, "maintenance": 1}
        stats = store.get_stats()
        assert stats["by_status"] == {"active": 1, "maintenance": 1}
        assert stats["active_jobs_sum"] == 60


def test_probe_host_candidates_finds_site_id_and_skips_maintenance(tmp_path: Path) -> None:
    fake = _FakeCxsClient(
        {
            "https://found.wd5.myworkdayjobs.com/wday/cxs/found/External/jobs": [(422, {}, '{"errorCode":"HTTP_422"}')],
            "https://found.wd5.myworkdayjobs.com/wday/cxs/found/Careers/jobs": [(200, {}, json.dumps({"total": 14}))],
            "https://maint.wd1.myworkdayjobs.com/wday/cxs/maint/External/jobs": [
                (303, {"Location": "https://community.workday.com/maintenance-page"}, "")
            ],
        }
    )

    with DiscoveryStore(tmp_path / "probe.db") as store, patch(
        "workday_discovery.validator.CxsClient", return_value=fake
    ):
        store.upsert_host_candidates(
            [
                ("found.wd5.myworkdayjobs.com", "found", "wd5", "cc_host_graph"),
                ("maint.wd1.myworkdayjobs.com", "maint", "wd1", "cc_host_graph"),
            ]
        )
        res = asyncio.run(
            probe_host_candidates(
                store,
                site_id_templates=("External", "Careers"),
                per_pod_delay=0.0,
                concurrency=2,
            )
        )
        assert res == {"hosts_checked": 1, "portals_found": 1}
        # maint.wd1 must remain unprobed so it can be retried after maintenance ends
        assert store.list_unprobed_hosts() == [("maint.wd1.myworkdayjobs.com", "maint", "wd1")]
        assert store.get_stats()["by_status"] == {"active": 1}


def test_probe_host_candidates_stops_early_on_network_error(tmp_path: Path) -> None:
    calls: list[str] = []

    class _ErrorClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def post_jobs(self, cxs_url: str, *, origin_host: str):
            calls.append(cxs_url)
            raise OSError("DNS failure")

    with DiscoveryStore(tmp_path / "probe_err.db") as store, patch(
        "workday_discovery.validator.CxsClient", return_value=_ErrorClient()
    ), patch("workday_discovery.validator.asyncio.sleep", return_value=None):
        store.upsert_host_candidates([("dead.wd5.myworkdayjobs.com", "dead", "wd5", "cc_host_graph")])
        res = asyncio.run(
            probe_host_candidates(store, site_id_templates=("External", "Careers", "Jobs"), per_pod_delay=0.0)
        )
        assert res == {"hosts_checked": 1, "portals_found": 0}
        # Should stop after the first failing guess (tried with 1 retry = 2 calls), not all 3 guesses
        assert len(calls) == 2
        assert store.list_unprobed_hosts() == []
