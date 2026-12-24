# Hirebase — Global Multi-ATS Job Aggregator

Metadata-first, fast-freshness job aggregator and direct-redirect platform across **8,365 verified active Workday portals** (`8,221` deduplicated boards, `4,400` companies), designed to run lean on a **GCP `e2-micro` (Standard Network Tier) + Turso (`libSQL`) + Cloudflare Workers/Next.js** and expand cleanly to **Greenhouse**, **Lever**, **Ashby**, **Oracle Cloud HCM**, and **SAP SuccessFactors**.

See [plan.md](plan.md) for the complete architecture, quota math, correctness invariants, and phased roadmap.

## Repository Layout

```text
├── workday_discovery/   # 4-layer portal discovery & live CXS validation pipeline
├── aggregator/          # Continuous velocity-tiered poller, GC, retention & Turso sync (in progress)
├── api/                 # Cloudflare Workers edge search, company & RSS API (in progress)
├── web/                 # Next.js 16 (React 19, Tailwind v4) frontend adapted for direct redirects
├── scripts/             # Phase 0.5 48-72h GCP e2-micro soak test (in progress)
├── tests/               # pytest unit and integration suite
└── plan.md              # Audit-verified v2 architecture and deployment plan
```

## Quick Start (Discovery)

```bash
pip install -e ".[dev]"
python -m pytest -v
python -m workday_discovery stats
```
