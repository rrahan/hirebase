"""Tests for WorkdayConnector pagination, redirect derivation, maintenance checks, and JD discard."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from aggregator.connectors.workday import WorkdayConnector, derive_redirect_url
from aggregator.models import BoardConfig, PollStatus


class _FakeTransport:
    def __init__(self, post_map: dict[int, tuple[int, dict[str, str], str]], get_map: dict[str, tuple[int, dict[str, str], str]] | None = None) -> None:
        self.post_map = post_map
        self.get_map = get_map or {}
        self.post_calls: list[dict[str, Any]] = []

    async def post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> tuple[int, dict[str, str], str]:
        self.post_calls.append(payload)
        off = int(payload["offset"])
        return self.post_map[off]

    async def get_text(self, url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], str]:
        return self.get_map[url]


def _sample_board(portal_type: str = "myworkdayjobs") -> BoardConfig:
    if portal_type == "myworkdaysite":
        return BoardConfig(
            id="workday:tjx:tjx_external",
            company_id="co-tjx",
            company_name="TJX",
            ats_type="workday",
            cluster_bucket="workday:wd1",
            host="wd1.myworkdaysite.com",
            tenant="tjx",
            site_id="TJX_EXTERNAL",
            base_url="https://wd1.myworkdaysite.com/recruiting/tjx/TJX_EXTERNAL",
            config={"cxs_url": "https://wd1.myworkdaysite.com/wday/cxs/tjx/TJX_EXTERNAL/jobs"},
        )
    return BoardConfig(
        id="workday:acme:careers",
        company_id="co-acme",
        company_name="Acme",
        ats_type="workday",
        cluster_bucket="workday:wd5",
        host="acme.wd5.myworkdayjobs.com",
        tenant="acme",
        site_id="Careers",
        base_url="https://acme.wd5.myworkdayjobs.com/Careers",
        config={"cxs_url": "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Careers/jobs"},
    )


def test_derive_redirect_url_matches_all_portal_types() -> None:
    assert (
        derive_redirect_url("https://acme.wd5.myworkdayjobs.com/Careers", "/job/NY/SWE_R1")
        == "https://acme.wd5.myworkdayjobs.com/Careers/job/NY/SWE_R1"
    )
    assert (
        derive_redirect_url("https://wd1.myworkdaysite.com/recruiting/tjx/TJX_EXTERNAL", "job/TX/Assoc_R2")
        == "https://wd1.myworkdaysite.com/recruiting/tjx/TJX_EXTERNAL/job/TX/Assoc_R2"
    )


def test_fetch_page_bootstrap_sort_and_maintenance_classification() -> None:
    conn = WorkdayConnector()
    board = _sample_board()
    tr = _FakeTransport(
        {
            0: (
                200,
                {},
                json.dumps(
                    {
                        "total": 2,
                        "jobPostings": [
                            {
                                "title": "Senior Software Engineer",
                                "externalPath": "/job/Austin/SWE_R1",
                                "locationsText": "Austin, TX",
                                "postedOn": "Posted 30+ Days Ago",
                                "bulletFields": ["R1"],
                            }
                        ],
                    }
                ),
            )
        }
    )
    res_boot = asyncio.run(conn.fetch_page(board, tr, offset=0, is_bootstrap=True))
    assert res_boot.status == PollStatus.OK
    job = res_boot.jobs[0]
    assert job.is_bootstrap is True
    assert job.sort_at == job.posted_approx_at
    assert job.sort_at != job.first_seen_at

    tr_maint = _FakeTransport({0: (303, {"Location": "https://community.workday.com/maintenance-page"}, "")})
    assert asyncio.run(conn.fetch_page(board, tr_maint)).status == PollStatus.MAINTENANCE

    # Missing postedOn during bootstrap must fall back to ~30d ago (not now_iso)
    tr_no_date = _FakeTransport(
        {
            0: (
                200,
                {},
                json.dumps(
                    {
                        "total": 1,
                        "jobPostings": [
                            {
                                "title": "Staff Engineer",
                                "externalPath": "/job/SF/Staff_R2",
                                "locationsText": "San Francisco, CA",
                                "bulletFields": ["R2"],
                            }
                        ],
                    }
                ),
            )
        }
    )
    undated = asyncio.run(conn.fetch_page(board, tr_no_date, offset=0, is_bootstrap=True)).jobs[0]
    assert undated.sort_at < undated.first_seen_at


def test_metadata_detail_extracts_country_and_discards_jd() -> None:
    conn = WorkdayConnector()
    board = _sample_board()
    tr_list = _FakeTransport(
        {
            0: (
                200,
                {},
                json.dumps(
                    {
                        "total": 1,
                        "jobPostings": [
                            {
                                "title": "Platform Engineer",
                                "externalPath": "/job/Remote/Platform_R9",
                                "locationsText": "2 Locations",
                                "postedOn": "Posted Today",
                                "bulletFields": ["R9"],
                            }
                        ],
                    }
                ),
            )
        }
    )
    page = asyncio.run(conn.fetch_page(board, tr_list))
    job = page.jobs[0]

    detail_url = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Careers/job/Remote/Platform_R9"
    tr_det = _FakeTransport(
        {},
        {
            detail_url: (
                200,
                {},
                json.dumps(
                    {
                        "jobPostingInfo": {
                            "jobDescription": "<p>HUGE HTML BLOB MUST NOT BE KEPT</p>",
                            "location": "Berlin",
                            "additionalLocations": ["Munich", "Hamburg"],
                            "remoteType": "Hybrid",
                            "timeType": "Full time",
                            "startDate": "2026-12-24",
                            "jobReqId": "R9",
                            "jobRequisitionLocation": {"country": {"alpha2Code": "DE"}},
                        }
                    }
                ),
            )
        },
    )
    meta = asyncio.run(conn.fetch_metadata_detail(board, job, tr_det))
    assert meta is not None
    assert meta.country_code == "DE"
    assert meta.additional_locs == ["Munich", "Hamburg"]
    assert meta.remote_type == "hybrid"
    assert meta.start_date == "2026-12-24T00:00:00Z"
    assert not hasattr(meta, "job_description")


def test_sweep_all_pages_gc_clean_vs_aborted() -> None:
    conn = WorkdayConnector()
    board = _sample_board()
    page0 = [{"title": f"Job {i}", "externalPath": f"/job/X/J_{i}", "bulletFields": [f"R{i}"]} for i in range(20)]
    page1 = [{"title": "Job 20", "externalPath": "/job/X/J_20", "bulletFields": ["R20"]}]
    tr_ok = _FakeTransport(
        {
            0: (200, {}, json.dumps({"total": 21, "jobPostings": page0})),
            20: (200, {}, json.dumps({"total": 21, "jobPostings": page1})),
        }
    )
    sweep_ok = asyncio.run(conn.sweep_all_pages(board, tr_ok))
    assert sweep_ok.is_clean_for_gc is True
    assert len(sweep_ok.jobs) == 21

    tr_fail = _FakeTransport(
        {
            0: (200, {}, json.dumps({"total": 21, "jobPostings": page0})),
            20: (429, {}, "rate limited"),
        }
    )
    sweep_fail = asyncio.run(conn.sweep_all_pages(board, tr_fail))
    assert sweep_fail.status == PollStatus.RATE_LIMITED
    assert sweep_fail.is_clean_for_gc is False
