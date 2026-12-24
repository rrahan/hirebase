"""Phase 0.5 Go/No-Go soak test for validating sustained per-pod Workday CXS rates from a GCP VM."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from workday_discovery.validator import CxsClient, classify_cxs_response, ValidationStatus

# Conservative per-request outbound byte estimate when kernel counters aren't available
# (TCP/TLS framing + HTTP/2 headers + ~65-byte JSON POST body + response ACKs).
EST_OUTBOUND_OVERHEAD_BYTES = 1200


@dataclass(slots=True)
class PodMetrics:
    """Mutable per-pod counters for a single soak stage."""

    statuses: Counter[str] = field(default_factory=Counter)
    http_codes: Counter[int] = field(default_factory=Counter)
    error_types: Counter[str] = field(default_factory=Counter)
    latencies_ms: list[float] = field(default_factory=list)
    est_outbound_bytes: int = 0
    total_requests: int = 0

    def record(
        self,
        status_label: str,
        http_code: int | None,
        latency_ms: float,
        outbound_bytes: int,
        error_type: str | None = None,
    ) -> None:
        self.total_requests += 1
        self.statuses[status_label] += 1
        if http_code is not None:
            self.http_codes[http_code] += 1
        if error_type:
            self.error_types[error_type] += 1
        # Cap stored latency sample buffer so 72h runs stay tiny in 1 GB RAM
        if len(self.latencies_ms) < 50_000:
            self.latencies_ms.append(latency_ms)
        self.est_outbound_bytes += outbound_bytes

    def to_summary(self, elapsed_s: float) -> dict[str, Any]:
        throttled = self.statuses.get(ValidationStatus.RATE_LIMITED.value, 0) + self.http_codes.get(403, 0)
        throttle_pct = (throttled / self.total_requests * 100.0) if self.total_requests else 0.0
        return {
            "total_requests": self.total_requests,
            "achieved_rps": round(self.total_requests / max(elapsed_s, 0.001), 3),
            "ok_active": self.statuses.get(ValidationStatus.ACTIVE.value, 0),
            "rate_429": self.statuses.get(ValidationStatus.RATE_LIMITED.value, 0),
            "forbidden_403": self.http_codes.get(403, 0),
            "maintenance": self.statuses.get(ValidationStatus.MAINTENANCE.value, 0),
            "invalid": self.statuses.get(ValidationStatus.INVALID.value, 0),
            "errors": self.statuses.get(ValidationStatus.ERROR.value, 0),
            "error_types": dict(self.error_types.most_common(5)),
            "throttle_pct": round(throttle_pct, 3),
            "p50_ms": round(percentile(self.latencies_ms, 50), 1),
            "p95_ms": round(percentile(self.latencies_ms, 95), 1),
            "est_outbound_bytes": self.est_outbound_bytes,
            "est_bytes_per_req": round(self.est_outbound_bytes / self.total_requests, 1) if self.total_requests else 0.0,
        }


def percentile(values: list[float], pct: float) -> float:
    """Compute linear-interpolated percentile, returning 0.0 for empty input."""
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo)


def estimate_outbound_bytes(cxs_url: str, origin_host: str) -> int:
    """Estimate outbound bytes for one CXS POST request including framing/headers/ACKs."""
    body_bytes = len(b'{"appliedFacets":{},"limit":1,"offset":0,"searchText":""}')
    return len(cxs_url.encode("utf-8")) + len(origin_host.encode("utf-8")) + body_bytes + EST_OUTBOUND_OVERHEAD_BYTES


def get_rss_mb() -> float | None:
    """Return current process RSS in MiB on Linux/POSIX if available."""
    status_path = Path("/proc/self/status")
    if status_path.exists():
        for line in status_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return round(int(parts[1]) / 1024.0, 1)
    try:
        import resource

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(rss / 1024.0, 1) if sys.platform != "darwin" else round(rss / (1024.0 * 1024.0), 1)
    except Exception:
        return None


def evaluate_go_no_go(
    stage_reports: list[dict[str, Any]],
    *,
    primary_pod: str = "wd1",
    min_wd1_rps: float = 1.2,
    max_throttle_pct: float = 0.5,
) -> dict[str, Any]:
    """Determine highest passing sustainable RPS per pod and overall Phase 0.5 verdict."""
    max_safe_rps: dict[str, float] = {}
    for report in stage_reports:
        target_rps = float(report["target_rps"])
        for pod, metrics in report["pods"].items():
            if metrics["total_requests"] == 0:
                continue
            if metrics["throttle_pct"] <= max_throttle_pct:
                prev = max_safe_rps.get(pod, 0.0)
                max_safe_rps[pod] = max(prev, min(target_rps, metrics["achieved_rps"]))

    wd1_safe = max_safe_rps.get(primary_pod, 0.0)
    passed = wd1_safe >= min_wd1_rps
    return {
        "gate_passed": passed,
        "primary_pod": primary_pod,
        "primary_pod_safe_rps": round(wd1_safe, 3),
        "required_min_rps": min_wd1_rps,
        "max_throttle_pct": max_throttle_pct,
        "max_safe_rps_by_pod": {k: round(v, 3) for k, v in sorted(max_safe_rps.items())},
        "recommendation": (
            "PASS: Lock pod_budget_rps at ~80% of max_safe_rps_by_pod (reserve ~25% for GC/metadata)."
            if passed
            else "HOLD: Lower poll budgets proportionally or test a non-hyperscaler egress IP before full rollout."
        ),
    }


def load_portals_by_pod(
    *,
    portals_json: Path | None,
    db_path: Path | None,
    pods: tuple[str, ...],
    max_per_pod: int = 200,
) -> dict[str, list[dict[str, str]]]:
    """Load deduplicated active portals grouped by pod from JSON export or SQLite DB."""
    rows: list[dict[str, Any]] = []
    if portals_json is not None:
        rows = json.loads(portals_json.read_text(encoding="utf-8"))
    elif db_path is not None:
        with sqlite3.connect(str(db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT portal_key, host, tenant, site_id, pod, portal_type, cxs_url, job_count "
                    "FROM portals WHERE validation_status = 'active' AND COALESCE(job_count, 0) > 0"
                ).fetchall()
            ]
    else:
        raise ValueError("Provide --portals-json or --db")

    seen_boards: set[tuple[str, str]] = set()
    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    ordered = sorted(
        rows,
        key=lambda r: (0 if r.get("portal_type") == "myworkdayjobs" else 1, -(r.get("job_count") or 0)),
    )
    for r in ordered:
        pod = (r.get("pod") or "").lower()
        if pod not in pods:
            continue
        bkey = (str(r["tenant"]).lower(), str(r["site_id"]).lower())
        if bkey in seen_boards:
            continue
        seen_boards.add(bkey)
        if len(grouped[pod]) < max_per_pod:
            grouped[pod].append(
                {
                    "portal_key": r["portal_key"],
                    "host": r["host"],
                    "cxs_url": r["cxs_url"],
                }
            )
    return dict(grouped)


async def _run_pod_stage(
    client: CxsClient,
    pod: str,
    portals: list[dict[str, str]],
    target_rps: float,
    duration_s: float,
    metrics: PodMetrics | None = None,
    inflight_sem: asyncio.Semaphore | None = None,
) -> PodMetrics:
    metrics = metrics if metrics is not None else PodMetrics()
    if not portals or target_rps <= 0 or duration_s <= 0:
        return metrics

    interval = 1.0 / target_rps
    end_at = time.monotonic() + duration_s
    next_fire = time.monotonic()
    in_flight: set[asyncio.Task[None]] = set()
    idx = 0

    async def _one_hit(p: dict[str, str]) -> None:
        t0 = time.monotonic()
        est_bytes = estimate_outbound_bytes(p["cxs_url"], p["host"])
        try:
            if inflight_sem is not None:
                async with inflight_sem:
                    code, headers, body = await client.post_jobs(p["cxs_url"], origin_host=p["host"])
            else:
                code, headers, body = await client.post_jobs(p["cxs_url"], origin_host=p["host"])
            latency = (time.monotonic() - t0) * 1000.0
            res = classify_cxs_response(code, headers, body, p["portal_key"])
            metrics.record(res.status.value, code, latency, est_bytes)
        except Exception as exc:
            latency = (time.monotonic() - t0) * 1000.0
            metrics.record(ValidationStatus.ERROR.value, None, latency, est_bytes, error_type=type(exc).__name__)

    while time.monotonic() < end_at:
        now = time.monotonic()
        if now < next_fire:
            await asyncio.sleep(min(next_fire - now, max(0.0, end_at - now)))
        if time.monotonic() >= end_at:
            break
        portal = portals[idx % len(portals)]
        idx += 1
        task = asyncio.create_task(_one_hit(portal))
        in_flight.add(task)
        task.add_done_callback(in_flight.discard)
        next_fire = max(next_fire + interval, time.monotonic())

    if in_flight:
        await asyncio.gather(*in_flight, return_exceptions=True)
    return metrics


async def _heartbeat_loop(
    stage_num: int,
    target_rps: float,
    live_metrics: dict[str, PodMetrics],
    interval_s: float,
    stop_event: asyncio.Event,
    live_jsonl: Path | None = None,
) -> None:
    last_wall = time.monotonic()
    last_cpu = time.process_time()
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_s)
            break
        except TimeoutError:
            pass
        now_wall = time.monotonic()
        now_cpu = time.process_time()
        cpu_pct = round((now_cpu - last_cpu) / max(now_wall - last_wall, 0.001) * 100.0, 1)
        last_wall, last_cpu = now_wall, now_cpu
        ts = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        rss = get_rss_mb()
        parts = []
        snap: dict[str, Any] = {
            "ts": ts,
            "stage": stage_num,
            "target_rps": target_rps,
            "cpu_pct": cpu_pct,
            "rss_mb": rss,
            "pods": {},
        }
        for pod, m in sorted(live_metrics.items()):
            ok = m.statuses.get(ValidationStatus.ACTIVE.value, 0)
            r429 = m.statuses.get(ValidationStatus.RATE_LIMITED.value, 0)
            r403 = m.http_codes.get(403, 0)
            err = m.statuses.get(ValidationStatus.ERROR.value, 0)
            err_detail = ""
            if m.error_types:
                top_name, top_n = m.error_types.most_common(1)[0]
                err_detail = f"[{top_name}:{top_n}]"
            parts.append(f"{pod}(req={m.total_requests} ok={ok} 429={r429} 403={r403} err={err}{err_detail})")
            snap["pods"][pod] = {
                "req": m.total_requests,
                "ok": ok,
                "429": r429,
                "403": r403,
                "err": err,
                "error_types": dict(m.error_types.most_common(3)),
            }
        print(f"[{ts}] stage={stage_num} rps={target_rps} cpu={cpu_pct}% rss={rss}MB | " + " ".join(parts), flush=True)
        if live_jsonl is not None:
            with live_jsonl.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(snap) + "\n")


async def run_soak_test(
    portals_by_pod: dict[str, list[dict[str, str]]],
    *,
    stages: list[float],
    duration_per_stage_s: float,
    out_jsonl: Path,
    cooldown_s: float = 10.0,
    heartbeat_s: float = 0.0,
    max_inflight: int = 10,
) -> dict[str, Any]:
    """Run sequential RPS ramp stages across target pods and emit JSONL + final verdict."""
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    stage_reports: list[dict[str, Any]] = []
    live_jsonl = out_jsonl.with_suffix(".heartbeat.jsonl") if heartbeat_s > 0 else None

    for stage_idx, target_rps in enumerate(stages):
        started_at = datetime.now(UTC).isoformat(timespec="seconds")
        t0 = time.monotonic()
        sorted_pods = sorted(portals_by_pod.items())
        live_metrics = {pod: PodMetrics() for pod, _ in sorted_pods}
        inflight_sem = asyncio.Semaphore(max_inflight) if max_inflight > 0 else None
        stop_hb = asyncio.Event()
        hb_task = (
            asyncio.create_task(
                _heartbeat_loop(stage_idx + 1, target_rps, live_metrics, heartbeat_s, stop_hb, live_jsonl)
            )
            if heartbeat_s > 0
            else None
        )
        # Fresh CxsClient per stage prevents long-lived session state drift over 48-72h runs.
        async with CxsClient(timeout=15.0, use_curl_cffi=True) as client:
            try:
                results = await asyncio.gather(
                    *(
                        _run_pod_stage(
                            client,
                            pod,
                            portals,
                            target_rps,
                            duration_per_stage_s,
                            live_metrics[pod],
                            inflight_sem,
                        )
                        for pod, portals in sorted_pods
                    )
                )
            finally:
                stop_hb.set()
                if hb_task is not None:
                    await hb_task
        elapsed = time.monotonic() - t0
        pod_summaries = {
            pod: res.to_summary(elapsed)
            for (pod, _), res in zip(sorted_pods, results, strict=True)
        }
        report = {
            "stage": stage_idx + 1,
            "target_rps": target_rps,
            "started_at": started_at,
            "elapsed_s": round(elapsed, 2),
            "rss_mb": get_rss_mb(),
            "pods": pod_summaries,
        }
        stage_reports.append(report)
        with out_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(report) + "\n")
        print(f"=== Stage {stage_idx + 1} complete ({target_rps} rps) ===", flush=True)
        if stage_idx < len(stages) - 1 and cooldown_s > 0:
            await asyncio.sleep(cooldown_s)

    verdict = evaluate_go_no_go(stage_reports)
    final = {"completed_at": datetime.now(UTC).isoformat(timespec="seconds"), "stages": stage_reports, "verdict": verdict}
    with out_jsonl.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"final_verdict": verdict}) + "\n")
    return final


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Phase 0.5 Workday per-pod soak test (run on GCP e2-micro)")
    parser.add_argument("--portals-json", type=Path, default=None, help="Path to active_portals.json")
    parser.add_argument("--db", type=Path, default=Path("data/workday.db"), help="Path to workday.db")
    parser.add_argument("--pods", default="wd1,wd3,wd5", help="Comma-separated pods to soak (default: wd1,wd3,wd5)")
    parser.add_argument("--stages", default="0.5,1.0,1.5,2.0", help="Comma-separated target RPS stages")
    parser.add_argument("--seconds-per-stage", type=float, default=64800.0, help="Duration per stage (default: 64800s = 18h)")
    parser.add_argument("--cooldown-seconds", type=float, default=60.0, help="Cooldown pause between stages")
    parser.add_argument("--max-per-pod", type=int, default=200, help="Sample pool size per pod")
    parser.add_argument("--max-inflight", type=int, default=10, help="Global semaphore cap on concurrent requests")
    parser.add_argument("--heartbeat-seconds", type=float, default=60.0, help="Live progress log interval (0 to disable)")
    parser.add_argument("--out-jsonl", type=Path, default=Path("soak_logs/soak_report.jsonl"))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    pods = tuple(p.strip().lower() for p in args.pods.split(",") if p.strip())
    stages = [float(s.strip()) for s in args.stages.split(",") if s.strip()]
    portals_by_pod = load_portals_by_pod(
        portals_json=args.portals_json,
        db_path=None if args.portals_json else args.db,
        pods=pods,
        max_per_pod=args.max_per_pod,
    )
    if not portals_by_pod:
        print("Error: no matching active portals found for requested pods", file=sys.stderr)
        return 1
    result = asyncio.run(
        run_soak_test(
            portals_by_pod,
            stages=stages,
            duration_per_stage_s=args.seconds_per_stage,
            out_jsonl=args.out_jsonl,
            cooldown_s=args.cooldown_seconds,
            heartbeat_s=args.heartbeat_seconds,
            max_inflight=args.max_inflight,
        )
    )
    print(json.dumps(result, indent=2))
    return 0 if result["verdict"]["gate_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
