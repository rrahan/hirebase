# Deployment Runbook — Hirebase Global Multi-ATS Aggregator

End-to-end guide for deploying the lean Phase 1 stack:
- **Worker / Poller:** GCP `e2-micro` (`us-central1`, `us-west1`, or `us-east1`), **Standard Network Tier**, 2 GB swap
- **Database:** Turso (`libSQL`, 5 GB free tier; Developer `$4.99/mo` if quota warnings appear)
- **Edge API:** Cloudflare Workers (`api/`)
- **Web Frontend:** Next.js 16 (`web/`)

> **Cost & Network Gotchas (Verify Before Turning On)**
> - **Network Tier:** GCP defaults new VMs to **Premium Tier** (only `1 GiB/mo` Always Free egress). You **must explicitly select Standard Network Tier**, which includes **`200 GiB/mo` free egress** (`$0.085/GiB` thereafter in NA/EU). Polling ~15–45 GB/mo on Premium Tier will trigger unexpected egress charges.
> - **External IPv4:** In-use ephemeral/static IPv4 on GCP costs **`$0.005/hr ≈ $3.65/mo`**. Set billing alerts at **`$1` / `$5` / `$10`** before running the soak test.
> - **Vendor portability:** All remote DB writes stay behind `RemoteStore` (`aggregator/storage/base.py`) so switching off Turso (e.g., following Supabase's October 2026 acquisition announcement or if quotas bind) requires implementing one adapter class.

---

## 1. Provision GCP `e2-micro` VM

1. Create an `e2-micro` instance in `us-central1-a` (or `us-west1-b` / `us-east1-b`), Debian 12, `30 GB` Standard persistent disk.
2. Under **Networking → Network interfaces → Network Service Tier**, explicitly choose **Standard** (not Premium).
3. Add `$1`, `$5`, and `$10` budget alerts in GCP Billing.
4. SSH into the VM and add a `2 GB` swap file (guards against transient RSS spikes on 1 GB RAM):

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

5. Install system dependencies and create a dedicated service user:

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip git sqlite3
sudo useradd --system --create-home --home-dir /opt/hirebase hirebase
sudo su - hirebase
git clone --branch global-ats/workday https://github.com/rrahan/hirebase.git /opt/hirebase/repo
```

Or deploy straight into `/opt/hirebase` and create the venv:

```bash
cd /opt/hirebase
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"
```

6. Copy your gitignored discovery export (`data/active_portals.json` or `data/workday.db`) to `/opt/hirebase/data/` via `scp`.

---

## 2. Phase 0.5 — Go/No-Go Soak Test (48–72 Hours)

Run the soak test **from the actual GCP `e2-micro` egress IP** before enabling 24/7 polling:

```bash
source /opt/hirebase/.venv/bin/activate
python scripts/soak_test.py \
  --portals-json data/active_portals.json \
  --pods wd1,wd3,wd5 \
  --stages 0.5,1.0,1.5,2.0 \
  --seconds-per-stage 64800 \
  --cooldown-seconds 60 \
  --out-jsonl soak_logs/soak_report.jsonl
```

Go/No-Go thresholds built into the script:
- `wd1` must sustain `>= 1.2 req/s` with `< 0.5%` HTTP `429`/`403`/maintenance responses.
- Record the highest clean RPS per pod into `/opt/hirebase/.env` (`WD1_RPS`, `WD3_RPS`, `WD5_RPS`, `DEFAULT_POD_RPS`).
- Confirm VM memory stays comfortably below `768 MiB` RSS and outbound bytes project well under `200 GiB/mo`.

---

## 3. Create & Initialize Turso Database

```bash
# Install Turso CLI locally or on the VM
turso db create hirebase-prod
turso db show hirebase-prod --url
turso db tokens create hirebase-prod
```

Configure `/opt/hirebase/.env` from `deploy/.env.example`:

```bash
cp deploy/.env.example /opt/hirebase/.env
chmod 600 /opt/hirebase/.env
# Fill in TURSO_DATABASE_URL, TURSO_AUTH_TOKEN, and verified pod RPS budgets
```

Seed the deduplicated `8,221` Workday boards and verify against SQLite first if desired:

```bash
set -a; source /opt/hirebase/.env; set +a
hirebase-aggregator --cache-db data/local_cache.db --remote turso seed-boards \
  --portals-json data/active_portals.json
```

Run the Day-1 bootstrap sweep (list `POST`s only, **`0` detail `GET`s**, sets `is_bootstrap=1` and `sort_at=posted_approx_at` so months-old jobs do not flood "Newest"):

```bash
hirebase-aggregator --cache-db data/local_cache.db --remote turso bootstrap \
  --concurrency 6 \
  --wd1-rps "${WD1_RPS:-1.2}"
```

Watch the Turso quota summary printed at the end (`50%` and `75%` warnings are logged automatically by `QuotaTracker`).

---

## 4. Enable the 24/7 systemd Daemon

```bash
sudo cp /opt/hirebase/deploy/aggregator.service /etc/systemd/system/hirebase-aggregator.service
sudo systemctl daemon-reload
sudo systemctl enable --now hirebase-aggregator
sudo journalctl -u hirebase-aggregator -f
```

Useful maintenance commands:

```bash
hirebase-aggregator --cache-db /opt/hirebase/data/local_cache.db stats
hirebase-aggregator --remote turso prune --retention-days 14
```

---

## 5. Deploy Cloudflare Workers Edge API (`api/`)

```bash
cd api
npm ci
npm run typecheck
npm test

npx wrangler secret put TURSO_DATABASE_URL
npx wrangler secret put TURSO_AUTH_TOKEN
# Update SITE_URL and ALLOWED_ORIGIN in api/wrangler.toml for your production domain
npx wrangler deploy
```

Smoke-test deployed endpoints:
- `GET /api/health`
- `GET /api/stats`
- `GET /api/jobs?limit=5`
- `GET /api/companies?limit=10`
- `GET /api/feed.xml`
- `GET /go/<job_id>` (returns `302` to employer URL or company fallback if closed)

---

## 6. Deploy Web Frontend (`web/`)

Set environment variables:
- `NEXT_PUBLIC_API_URL` = your deployed Workers API URL (e.g., `https://api.hirebase.xyz`)
- `NEXT_PUBLIC_SITE_URL` = your public frontend URL (e.g., `https://hirebase.xyz`)
- `NEXT_PUBLIC_MAINTENANCE_MODE` = `false`

Local production verification:

```bash
cd web
npm ci
npm run build
```

Cloudflare Workers deployment note:
- Legacy `@cloudflare/next-on-pages` is superseded. Cloudflare recommends **`@opennextjs/cloudflare`** (OpenNext) for existing Next.js apps or **`vinext`** for greenfield Vite-based Workers builds.
- Note that `@opennextjs/cloudflare@1.21.2` declares peer dependency `next: ">=15.5.31 <16 || >=16.5.2"`, while `web/` currently pins `next: 16.1.0`. Before adding `@opennextjs/cloudflare`, either bump `next` in `web/` to `>=16.5.2` (re-testing `npm run build`), or deploy `web/` on Vercel / Node container while keeping `api/` on Cloudflare Workers.

---

## 7. Operational Safeguards & Compliance

- **Quota monitoring:** Monitor Turso `rows_read` and `rows_written` monthly (`500M` read / `10M` written on free tier; queries return `BLOCKED` if exceeded). Broad single-token FTS searches automatically default to a 30-day window and `LIMIT 400` inside `api/src/index.ts`.
- **Employer opt-out:** The `/contact` page lists `hello@hirebase.xyz` for board delisting requests. Set `boards.status = 'disabled'` and remove the board from `local_cache.db` when honoring an opt-out.
- **Legal review:** Public ATS scraping (including TLS-impersonated requests) carries terms-of-service and blocking risks. Obtain legal review before commercializing.
