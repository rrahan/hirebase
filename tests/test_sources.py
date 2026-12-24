"""Tests for discovery layers (Common Crawl, Wayback, Careers, Seeds)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import httpx

from workday_discovery.sources.careers import discover_from_careers, load_domains_file
from workday_discovery.sources.common_crawl import discover_common_crawl
from workday_discovery.sources.seeds import import_seeds_from_file
from workday_discovery.sources.wayback import discover_wayback, parse_wayback_resume_response
from workday_discovery.storage import DiscoveryStore


def test_parse_wayback_resume_response() -> None:
    raw = json.dumps(
        [
            ["original", "statuscode"],
            ["https://acme.wd5.myworkdayjobs.com/en-US/Careers", "200"],
            [],
            ["NEXT_TOKEN_123"],
        ]
    )
    rows, key = parse_wayback_resume_response(raw)
    assert rows == [["https://acme.wd5.myworkdayjobs.com/en-US/Careers", "200"]]
    assert key == "NEXT_TOKEN_123"

    raw_last = json.dumps(
        [
            ["original", "statuscode"],
            ["https://beta.wd5.myworkdayjobs.com/Jobs", "200"],
        ]
    )
    rows2, key2 = parse_wayback_resume_response(raw_last)
    assert len(rows2) == 1
    assert key2 is None


def test_common_crawl_discovery_and_checkpoint_resume(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if url.endswith("collinfo.json"):
            return httpx.Response(
                200,
                json=[{"id": "CC-MAIN-2026-47", "cdx-api": "https://index.commoncrawl.org/CC-MAIN-2026-47-index"}],
            )
        if "showNumPages=true" in url:
            return httpx.Response(200, json={"pages": 1})
        if "page=0" in url and "myworkdayjobs.com" in url:
            body = "\n".join(
                [
                    json.dumps({"url": "https://3m.wd1.myworkdayjobs.com/en-US/Search", "status": "200"}),
                    json.dumps({"url": "https://viscofan.impl-wd103.myworkdayjobs.com/External", "status": "200"}),
                ]
            )
            return httpx.Response(200, text=body)
        if "page=0" in url and "myworkdaysite.com" in url:
            body = json.dumps({"url": "https://wd1.myworkdaysite.com/de-DE/recruiting/avnet/External", "status": "200"})
            return httpx.Response(200, text=body)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def mock_client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    with DiscoveryStore(tmp_path / "cc.db") as store, patch(
        "workday_discovery.sources.common_crawl.httpx.AsyncClient", side_effect=mock_client_factory
    ):
        res1 = asyncio.run(discover_common_crawl(store, num_crawls=1, min_interval=0.0))
        assert res1["pages_fetched"] == 2
        assert res1["portals_inserted"] == 2

        calls_before = len(calls)
        res2 = asyncio.run(discover_common_crawl(store, num_crawls=1, min_interval=0.0))
        assert res2["pages_fetched"] == 0
        # Should only fetch collinfo + showNumPages, not page=0 again
        assert not any("page=0" in c for c in calls[calls_before:])


def test_wayback_discovery_resume_key_pagination(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "resumeKey=" not in url:
            payload = [
                ["original", "statuscode"],
                ["https://alpha.wd5.myworkdayjobs.com/Careers", "200"],
                [],
                ["TOKEN_PAGE_2"],
            ]
            return httpx.Response(200, json=payload)
        payload = [
            ["original", "statuscode"],
            ["https://omega.wd5.myworkdayjobs.com/en-US/External", "200"],
        ]
        return httpx.Response(200, json=payload)

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def mock_client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    with DiscoveryStore(tmp_path / "wb.db") as store, patch(
        "workday_discovery.sources.wayback.httpx.AsyncClient", side_effect=mock_client_factory
    ):
        res = asyncio.run(
            discover_wayback(store, shards=("wd5.myworkdayjobs.com",), min_interval=0.0)
        )
        assert res["shards_completed"] == 1
        assert res["batches_fetched"] == 2
        assert res["portals_inserted"] == 2

        # Second run should immediately see shard checkpoint completed
        res2 = asyncio.run(
            discover_wayback(store, shards=("wd5.myworkdayjobs.com",), min_interval=0.0)
        )
        assert res2["batches_fetched"] == 0
        assert res2["shards_completed"] == 1


def test_careers_reverse_crawl_and_domains_loader(tmp_path: Path) -> None:
    dom_file = tmp_path / "companies.csv"
    dom_file.write_text("company_name,domain\nAcme Corp,acme.com\nCustom Inc,custom.io\n", encoding="utf-8")
    loaded = load_domains_file(dom_file)
    assert loaded == [("acme.com", "Acme Corp"), ("custom.io", "Custom Inc")]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://acme.com/careers":
            return httpx.Response(
                302,
                headers={"Location": "https://acme.wd5.myworkdayjobs.com/en-US/AcmeCareers"},
            )
        if url == "https://acme.wd5.myworkdayjobs.com/en-US/AcmeCareers":
            return httpx.Response(200, text="<html><body>Workday</body></html>")
        if url == "https://custom.io/careers":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text='<html><script>fetch("/wday/cxs/custominc/MainSite/jobs")</script></html>',
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def mock_client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    with DiscoveryStore(tmp_path / "careers.db") as store, patch(
        "workday_discovery.sources.careers.httpx.AsyncClient", side_effect=mock_client_factory
    ):
        res = asyncio.run(discover_from_careers(store, loaded, concurrency=2, checkpoint_key="careers:test.csv"))
        assert res["domains_scanned"] == 2
        assert res["domains_skipped"] == 0
        assert res["portals_inserted"] == 2
        portals = {p.tenant: p for p in store.get_portals_for_validation()}
        assert portals["acme"].company_domain == "acme.com"
        assert portals["acme"].company_name == "Acme Corp"
        assert portals["custominc"].portal_type == "custom_cxs"

        # Second run with same checkpoint_key skips already scanned domains
        res2 = asyncio.run(discover_from_careers(store, loaded, concurrency=2, checkpoint_key="careers:test.csv"))
        assert res2["domains_scanned"] == 0
        assert res2["domains_skipped"] == 2


def test_wayback_handles_shard_failure_gracefully(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "wd1.myworkdayjobs.com" in url:
            return httpx.Response(503, text="Temporarily Offline")
        if "wd3.myworkdayjobs.com" in url:
            return httpx.Response(200, text="<html>empty gateway error</html>")
        return httpx.Response(
            200,
            json=[
                ["original", "statuscode"],
                ["https://ok.wd5.myworkdayjobs.com/External", "200"],
            ],
        )

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def mock_client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    with DiscoveryStore(tmp_path / "wb_err.db") as store, patch(
        "workday_discovery.sources.wayback.httpx.AsyncClient", side_effect=mock_client_factory
    ), patch("workday_discovery.http_client.asyncio.sleep", return_value=None):
        res = asyncio.run(
            discover_wayback(
                store,
                shards=("wd1.myworkdayjobs.com", "wd3.myworkdayjobs.com", "wd5.myworkdayjobs.com"),
                min_interval=0.0,
            )
        )
        assert res["errors"] == 2
        assert res["shards_completed"] == 1
        assert res["portals_inserted"] == 1


def test_seed_import_json_csv_txt(tmp_path: Path) -> None:
    json_file = tmp_path / "seeds.json"
    json_file.write_text(
        json.dumps(
            [
                {"company": "Nvidia", "url": "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"},
                {"company": "Reddy Ice", "host": "reddyice.myworkdayjobs.com", "tenant": "reddyice", "site_id": "ReddyIceExternal"},
            ]
        ),
        encoding="utf-8",
    )
    txt_file = tmp_path / "extra.txt"
    txt_file.write_text("https://wd1.myworkdaysite.com/en-US/recruiting/avnet/External\n", encoding="utf-8")

    with DiscoveryStore(tmp_path / "seeds.db") as store:
        r1 = import_seeds_from_file(store, json_file)
        r2 = import_seeds_from_file(store, txt_file)
        assert r1["portals_inserted"] == 2
        assert r2["portals_inserted"] == 1
        assert store.get_stats()["total_portals"] == 3
