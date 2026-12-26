"""Workday CXS metadata-only connector (POST /jobs + optional metadata-only GET discarding JD)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from aggregator.connectors.base import HttpTransport
from aggregator.models import BoardConfig, FullSweepResult, HeadPageResult, JobSummary, MetadataDetail, PollStatus
from aggregator.parsers.normalize import (
    extract_req_id,
    extract_title_tags,
    hash_external_path,
    infer_remote_type,
    make_dedup_key,
    make_job_id,
    parse_posted_approx,
    utc_now_iso,
)

try:
    from curl_cffi.requests import AsyncSession as CurlAsyncSession

    HAS_CURL_CFFI = True
except ImportError:  # pragma: no cover
    CurlAsyncSession = None  # type: ignore[assignment]
    HAS_CURL_CFFI = False

import httpx

WORKDAY_PAGE_SIZE = 20
_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class CurlHttpTransport:
    """Async transport preferring curl_cffi Chrome TLS with allow_redirects=False."""

    def __init__(self, *, timeout: float = 15.0, use_curl_cffi: bool = True) -> None:
        self.timeout = timeout
        self.use_curl_cffi = use_curl_cffi and HAS_CURL_CFFI
        self._curl: Any = None
        self._httpx: httpx.AsyncClient | None = None

    async def __aenter__(self) -> CurlHttpTransport:
        if self.use_curl_cffi and CurlAsyncSession is not None:
            self._curl = CurlAsyncSession(impersonate="chrome", timeout=self.timeout)
        else:
            self._httpx = httpx.AsyncClient(
                follow_redirects=False,
                timeout=self.timeout,
                headers={"User-Agent": _DEFAULT_UA},
            )
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._curl is not None:
            await self._curl.close()
        if self._httpx is not None:
            await self._httpx.aclose()

    async def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> tuple[int, dict[str, str], str]:
        if self._curl is not None:
            resp = await self._curl.post(
                url,
                json=payload,
                headers=headers,
                allow_redirects=False,
                discard_cookies=True,
            )
            return resp.status_code, dict(resp.headers), resp.text
        assert self._httpx is not None
        resp = await self._httpx.post(url, json=payload, headers=headers)
        return resp.status_code, dict(resp.headers), resp.text

    async def get_text(
        self,
        url: str,
        headers: dict[str, str],
    ) -> tuple[int, dict[str, str], str]:
        if self._curl is not None:
            resp = await self._curl.get(
                url,
                headers=headers,
                allow_redirects=False,
                discard_cookies=True,
            )
            return resp.status_code, dict(resp.headers), resp.text
        assert self._httpx is not None
        resp = await self._httpx.get(url, headers=headers)
        return resp.status_code, dict(resp.headers), resp.text


def _is_maintenance_redirect(status_code: int, headers: dict[str, str]) -> bool:
    if status_code not in (301, 302, 303, 307, 308):
        return False
    lowered = {k.lower(): v for k, v in headers.items()}
    loc = (lowered.get("location") or "").lower()
    return "maintenance-page" in loc or "/wday/drs/outage" in loc


def _classify_http_failure(status_code: int, headers: dict[str, str]) -> tuple[PollStatus, str]:
    if _is_maintenance_redirect(status_code, headers):
        return PollStatus.MAINTENANCE, f"Workday maintenance redirect ({status_code})"
    if status_code == 503:
        return PollStatus.MAINTENANCE, "HTTP 503"
    if status_code == 429:
        return PollStatus.RATE_LIMITED, "HTTP 429"
    if status_code in (301, 302, 303, 307, 308):
        return PollStatus.INVALID, f"Unexpected redirect ({status_code})"
    return PollStatus.INVALID, f"HTTP {status_code}"


def derive_redirect_url(base_url: str, external_path: str) -> str:
    """Build official employer redirect URL without fetching job detail pages."""
    base = base_url.rstrip("/")
    path = external_path if external_path.startswith("/") else f"/{external_path}"
    return f"{base}{path}"


def _extract_facet_splits(facets: list[dict[str, Any]], reported_total: int) -> list[dict[str, list[str]]]:
    """Build appliedFacets slices from Workday facets when deep offset pagination fails."""
    candidates: list[tuple[str, list[dict[str, Any]]]] = []
    for facet in facets:
        param = facet.get("facetParameter")
        vals = facet.get("values") or []
        if param and vals and isinstance(vals[0], dict) and "id" in vals[0]:
            candidates.append((param, vals))
        elif param == "locationMainGroup" and vals:
            for sub in vals:
                sp = sub.get("facetParameter")
                svals = sub.get("values") or []
                if sp and svals and isinstance(svals[0], dict) and "id" in svals[0]:
                    candidates.append((sp, svals))

    # Prefer a facet whose counts sum close to reported_total and has manageable partitions
    for param, vals in sorted(candidates, key=lambda x: len(x[1])):
        valid_ids = [v["id"] for v in vals if isinstance(v.get("id"), str) and (v.get("count") or 0) > 0]
        if len(valid_ids) >= 2 and all((v.get("count") or 0) < reported_total for v in vals):
            return [{param: [fid]} for fid in valid_ids]
    return []


class WorkdayConnector:
    """Connector for Workday CXS career portals (`myworkdayjobs.com` & `myworkdaysite.com`)."""

    ats_type = "workday"
    supports_metadata_detail = True

    def cluster_bucket(self, board: BoardConfig) -> str:
        return board.cluster_bucket

    @staticmethod
    def _cxs_base(board: BoardConfig) -> str:
        cxs_url = str(board.config.get("cxs_url") or "")
        if cxs_url.endswith("/jobs"):
            return cxs_url[:-5]
        return f"https://{board.host}/wday/cxs/{board.tenant}/{board.site_id}"

    @staticmethod
    def _headers(board: BoardConfig) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Origin": f"https://{board.host}",
        }

    def _parse_posting(
        self,
        board: BoardConfig,
        raw: dict[str, Any],
        *,
        is_bootstrap: bool,
        now: datetime | None = None,
    ) -> JobSummary | None:
        title = (raw.get("title") or "").strip()
        ext_path = (raw.get("externalPath") or "").strip()
        if not title or not ext_path:
            return None
        if not ext_path.startswith("/"):
            ext_path = f"/{ext_path}"

        now_iso = utc_now_iso(now)
        posted_label = (raw.get("postedOn") or "").strip() or None
        posted_approx = parse_posted_approx(posted_label, now=now)
        locations_text = (raw.get("locationsText") or "").strip() or None
        req_id = extract_req_id(raw.get("bulletFields"), ext_path)
        time_type = (raw.get("timeType") or "").strip() or None

        # On bootstrap, order by approximate posting date; default missing postedOn to 30d ago
        # so undated bootstrap rows never bury boards that genuinely posted today.
        if is_bootstrap:
            if posted_approx:
                sort_at = posted_approx
            else:
                ref = (now or datetime.now(UTC)).astimezone(UTC)
                sort_at = (
                    (ref - timedelta(days=30))
                    .replace(hour=0, minute=0, second=0, microsecond=0)
                    .isoformat()
                    .replace("+00:00", "Z")
                )
        else:
            sort_at = now_iso

        return JobSummary(
            id=make_job_id(board.id, ext_path),
            board_id=board.id,
            company_id=board.company_id,
            ats_type=self.ats_type,
            external_path=ext_path,
            path_hash=hash_external_path(ext_path),
            title=title,
            company_name=board.company_name,
            external_req_id=req_id,
            dedup_key=make_dedup_key(board.tenant, req_id),
            locations_text=locations_text,
            remote_type=infer_remote_type(title, locations_text),
            time_type=time_type,
            tags_text=extract_title_tags(title),
            posted_label=posted_label,
            posted_approx_at=posted_approx,
            is_bootstrap=is_bootstrap,
            sort_at=sort_at,
            first_seen_at=now_iso,
            is_active=True,
        )

    async def fetch_page(
        self,
        board: BoardConfig,
        transport: HttpTransport,
        *,
        offset: int = 0,
        applied_facets: dict[str, list[str]] | None = None,
        is_bootstrap: bool = False,
        now: datetime | None = None,
    ) -> HeadPageResult:
        cxs_url = f"{self._cxs_base(board)}/jobs"
        payload = {
            "appliedFacets": applied_facets or {},
            "limit": WORKDAY_PAGE_SIZE,
            "offset": offset,
            "searchText": "",
        }
        try:
            code, headers, body = await transport.post_json(cxs_url, payload, self._headers(board))
        except Exception as exc:
            return HeadPageResult(status=PollStatus.ERROR, error=str(exc))

        if code != 200:
            status, err = _classify_http_failure(code, headers)
            return HeadPageResult(status=status, http_status=code, error=err)

        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return HeadPageResult(status=PollStatus.INVALID, http_status=code, error="Non-JSON CXS response")

        if not isinstance(data, dict) or ("total" not in data and "jobPostings" not in data):
            return HeadPageResult(status=PollStatus.INVALID, http_status=code, error="Missing total/jobPostings")

        total = data.get("total")
        reported_total = int(total) if isinstance(total, int) else None
        jobs: list[JobSummary] = []
        for item in data.get("jobPostings") or []:
            if isinstance(item, dict):
                parsed = self._parse_posting(board, item, is_bootstrap=is_bootstrap, now=now)
                if parsed is not None:
                    jobs.append(parsed)

        return HeadPageResult(
            status=PollStatus.OK,
            jobs=jobs,
            reported_total=reported_total,
            http_status=code,
            facets=data.get("facets") or [],
        )

    async def sweep_all_pages(
        self,
        board: BoardConfig,
        transport: HttpTransport,
        *,
        wait_fn: Callable[[str], Any] | None = None,
        is_bootstrap: bool = False,
        max_pages: int = 1200,
    ) -> FullSweepResult:
        """Paginate every job on a board; falls back to facet splitting if deep offset fails."""
        bucket = self.cluster_bucket(board)
        if wait_fn is not None:
            await wait_fn(bucket)
        first = await self.fetch_page(board, transport, offset=0, is_bootstrap=is_bootstrap)
        if first.status != PollStatus.OK:
            return FullSweepResult(status=first.status, pages_fetched=1, error=first.error)

        reported_total = first.reported_total if first.reported_total is not None else len(first.jobs)
        seen_paths: dict[str, JobSummary] = {j.external_path: j for j in first.jobs}
        pages_fetched = 1

        if reported_total <= WORKDAY_PAGE_SIZE or not first.jobs:
            return FullSweepResult(
                status=PollStatus.OK,
                jobs=list(seen_paths.values()),
                reported_total=reported_total,
                pages_fetched=pages_fetched,
            )

        offset = WORKDAY_PAGE_SIZE
        offset_failed = False
        while offset < reported_total and pages_fetched < max_pages:
            if wait_fn is not None:
                await wait_fn(bucket)
            page = await self.fetch_page(board, transport, offset=offset, is_bootstrap=is_bootstrap)
            pages_fetched += 1
            if page.status == PollStatus.OK:
                if not page.jobs:
                    break
                for j in page.jobs:
                    seen_paths.setdefault(j.external_path, j)
                offset += WORKDAY_PAGE_SIZE
                continue

            if page.http_status in (400, 422) and offset >= 1900 and first.facets:
                offset_failed = True
                break
            return FullSweepResult(
                status=page.status,
                jobs=list(seen_paths.values()),
                reported_total=reported_total,
                pages_fetched=pages_fetched,
                error=page.error,
            )

        if offset_failed:
            splits = _extract_facet_splits(first.facets, reported_total)
            for facet_filter in splits:
                sub_offset = 0
                while pages_fetched < max_pages:
                    if wait_fn is not None:
                        await wait_fn(bucket)
                    sub = await self.fetch_page(
                        board,
                        transport,
                        offset=sub_offset,
                        applied_facets=facet_filter,
                        is_bootstrap=is_bootstrap,
                    )
                    pages_fetched += 1
                    if sub.status != PollStatus.OK:
                        return FullSweepResult(
                            status=sub.status,
                            jobs=list(seen_paths.values()),
                            reported_total=reported_total,
                            pages_fetched=pages_fetched,
                            error=sub.error,
                        )
                    if not sub.jobs:
                        break
                    for j in sub.jobs:
                        seen_paths.setdefault(j.external_path, j)
                    sub_total = sub.reported_total or 0
                    sub_offset += WORKDAY_PAGE_SIZE
                    if sub_offset >= sub_total:
                        break

        return FullSweepResult(
            status=PollStatus.OK,
            jobs=list(seen_paths.values()),
            reported_total=reported_total,
            pages_fetched=pages_fetched,
        )

    async def fetch_metadata_detail(
        self,
        board: BoardConfig,
        job: JobSummary,
        transport: HttpTransport,
    ) -> MetadataDetail | None:
        """Fetch structured metadata for a newly discovered job, discarding jobDescription."""
        detail_url = f"{self._cxs_base(board)}{job.external_path}"
        try:
            code, _, body = await transport.get_text(detail_url, {"Accept": "application/json"})
        except Exception:
            return None
        if code != 200:
            return None
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return None
        info = payload.get("jobPostingInfo")
        if not isinstance(info, dict):
            return None

        # Explicitly ignore info["jobDescription"] so zero JD text enters memory/DB pipelines.
        country_code: str | None = None
        req_loc = info.get("jobRequisitionLocation")
        if isinstance(req_loc, dict) and isinstance(req_loc.get("country"), dict):
            cc = req_loc["country"].get("alpha2Code")
            if isinstance(cc, str) and len(cc) == 2:
                country_code = cc.upper()

        add_locs = info.get("additionalLocations")
        additional_locs = [str(loc).strip() for loc in add_locs if str(loc).strip()] if isinstance(add_locs, list) else None

        explicit_remote = info.get("remoteType") if isinstance(info.get("remoteType"), str) else None
        location_text = info.get("location") if isinstance(info.get("location"), str) else None
        time_type = info.get("timeType") if isinstance(info.get("timeType"), str) else None
        start_date = info.get("startDate") if isinstance(info.get("startDate"), str) else None
        req_id = info.get("jobReqId") if isinstance(info.get("jobReqId"), str) else None

        return MetadataDetail(
            country_code=country_code,
            additional_locs=additional_locs or None,
            location_text=location_text,
            remote_type=infer_remote_type(job.title, location_text, explicit=explicit_remote),
            time_type=time_type,
            start_date=f"{start_date}T00:00:00Z" if start_date and len(start_date) == 10 else None,
            req_id=req_id,
        )
