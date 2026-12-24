"""Tests for metadata normalization, relative date parsing, dedup keys, and title tags."""

from __future__ import annotations

from datetime import UTC, datetime

from aggregator.parsers.normalize import (
    extract_req_id,
    extract_title_tags,
    infer_remote_type,
    make_dedup_key,
    make_slug,
    parse_posted_approx,
)


def test_parse_posted_approx_orders_stale_behind_recent() -> None:
    ref = datetime(2026, 12, 24, 10, 30, tzinfo=UTC)
    today = parse_posted_approx("Posted Today", now=ref)
    yesterday = parse_posted_approx("Posted Yesterday", now=ref)
    three_days = parse_posted_approx("Posted 3 Days Ago", now=ref)
    thirty_plus = parse_posted_approx("Posted 30+ Days Ago", now=ref)

    assert today == "2026-12-24T00:00:00Z"
    assert yesterday == "2026-12-23T00:00:00Z"
    assert three_days == "2026-12-21T00:00:00Z"
    assert thirty_plus == "2026-11-09T00:00:00Z"
    assert today > yesterday > three_days > thirty_plus


def test_remote_type_tags_req_id_and_dedup_key() -> None:
    assert infer_remote_type("Senior Backend Engineer (Remote)", "New York, NY") == "remote"
    assert infer_remote_type("Data Analyst", "London - Hybrid") == "hybrid"
    assert infer_remote_type("Store Associate", "Miami, FL") == "unknown"
    assert infer_remote_type("Engineer", "Austin", explicit="Remote - US") == "remote"

    assert "senior" in extract_title_tags("Senior Software Engineer")
    assert "software" in extract_title_tags("Senior Software Engineer")
    assert "intern" in extract_title_tags("Summer Data Science Intern")

    assert extract_req_id(["R214405"], "/job/NY/Role_R214405") == "R214405"
    assert extract_req_id([], "/job/NY/Role_JR9912") == "JR9912"

    assert make_dedup_key("Acme", "R123") == make_dedup_key("acme", "r123")
    assert make_dedup_key("Acme", None) is None
    assert make_slug("NVIDIA Corporation!") == "nvidia-corporation"
