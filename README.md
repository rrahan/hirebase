# Hirebase — Global Multi-ATS Job Aggregator

Metadata-first, fast-freshness job aggregator and direct-redirect platform across **8,365 verified active Workday portals** (`8,221` deduplicated boards, `4,400` companies), running lean on **GCP `e2-micro` (Standard Network Tier) + Turso (`libSQL`) + Cloudflare Workers + Next.js 16**.

The connector architecture (`aggregator/connectors/base.py`) is built to add **Greenhouse**, **Lever**, and **Ashby** next, followed by **Oracle Cloud HCM** and **SAP SuccessFactors**.

See [plan.md](plan.md) for the audit-verified v2 architecture and [docs/DEPLOY.md](docs/DEPLOY.md) for the full production runbook.

## Repository Layout

```text
├── workday_discovery/   # 4-layer portal discovery & live CXS validation pipeline
├── aggregator/          # Velocity-tiered poller, 2-strike GC, retention prune & Turso RemoteStore
├── api/                 # Cloudflare Workers edge API (jobs, companies, stats, RSS, /go redirects)
├── web/                 # Next.js 16 (React 19, Tailwind v4) frontend adapted for direct redirects
├── scripts/             # Phase 0.5 48–72h GCP e2-micro soak-test script
├── deploy/              # systemd unit & VM environment template
├── docs/DEPLOY.md       # Step-by-step GCP, Turso, Workers & Web deployment guide
├── tests/               # Python pytest suite (37 tests)
└── plan.md              # Audit-verified v2 architecture and deployment blueprint
```

## Quick Verification

### Python Discovery & Aggregator
```bash
pip install -e ".[dev]"
python -m pytest -v
hirebase-aggregator --help
```

### Cloudflare Workers Edge API
```bash
cd api
npm ci
npm run typecheck
npm test
```

### Next.js Web Frontend
```bash
cd web
cp .env.example .env.local
npm ci
npm run build
```

> Local discovery exports and SQLite databases (`data/`, `*.db*`, `soak_logs/`, `.env*`) are gitignored and never committed.
