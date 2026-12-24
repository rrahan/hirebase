# Workday & Multi-ATS Job Aggregator — Master Architecture & Implementation Plan (v2)

> **Document Purpose:** Revised, audit-verified blueprint for building a metadata-first, fast-freshness, multi-ATS job aggregator on top of the **8,365 verified active Workday portals** (`8,221` deduplicated boards) in this repository. Incorporates every fix from the v1 architecture review: realistic **GCP Standard Tier egress & `$3.65/mo` IPv4 budget**, **velocity-based `wd1` scheduling**, **48–72h VM soak test gate**, **Turso scan/write quota hygiene**, **bootstrap `sort_at` separation**, **correctness guards**, **multi-board tenant dedup**, **optional metadata-only detail enrichment for new jobs**, **Cloudflare Workers (`vinext`/OpenNext)**, and **Greenhouse/Lever/Ashby-first ATS expansion**.

---

## 1. Product Model, Tradeoffs & Cost Reality

### 1.1 Product Model: Lightweight Job Cards + Direct Employer Redirect
- **No JD storage:** Display job cards (`title`, `company_name`, `locations_text`, `country_code`, `remote_type`, `time_type`, `external_req_id`, `posted_approx_at`, `sort_at`). Clicking redirects straight to the employer's official posting URL (derived at read time from `boards.base_url + jobs.external_path`, never stored twice).
- **Optional Post-Bootstrap Detail Enrichment (Metadata Only, JD Discarded):**
  - **Bootstrap:** `0` detail `GET` calls (`60,524` list `POST`s only).
  - **Steady-state new jobs only:** Optionally call `GET /wday/cxs/{tenant}/{site_id}{externalPath}` solely to extract **`country.alpha2Code`**, **`additionalLocations`**, **`remoteType`**, **`startDate`**, and **`timeType`**, then **discard `jobDescription` immediately**.
  - At an illustrative ~`10k–25k` new jobs/day, that adds only `~0.12–0.30 req/s` across all pods combined while enabling real country filtering and resolving `"2 Locations"` strings.
- **Acquisition & SEO Reality Check:**
  - Google `JobPosting` structured data explicitly requires 5 fields including full visible **`description`** on individual job pages (`title`, `description`, `datePosted`, `hiringOrganization`, `jobLocation`). Metadata-only redirect cards **will not qualify for Google for Jobs**.
  - Plan alternative acquisition channels from Day 1: company directory pages (`/companies/[slug]` across `4,400+` employers), "Just Posted" real-time feeds, RSS/JSON/email/webhook alerts for saved searches, niche community sharing (e.g. SWE/new-grad/remote filters), and clean shareable filter URLs.

### 1.2 Realistic Monthly Cost (~`$3.65/mo`, Not Literal `$0/mo`)
- **GCP `e2-micro` compute + `30 GB` Standard HDD** in `us-central1` / `us-west1` / `us-east1`: **`$0`** (Always Free).
- **GCP Standard Network Tier (`200 GiB/mo` free egress):** **`$0`** up to `200 GiB/mo` (`$0.085/GiB` thereafter in NA/EU). **Must be selected explicitly** — GCP defaults to **Premium Tier** (`1 GiB/mo` free only!).
- **GCP in-use external IPv4 address:** **`$0.005/hr ≈ $3.65/month`** (NOT part of Always Free; IPv6-only avoids this fee but cannot directly reach IPv4-only Workday endpoints).
- **Turso Free (`5 GB`) or CockroachDB Basic (`10 GiB`) + Cloudflare Free (Workers/Static Assets):** **`$0`** while within quotas (`$4.99/mo` Turso Developer path exists if traffic outgrows `500M` reads/mo).
- **During 90-day `$300` GCP Trial:** All of the above (plus optional fast bootstrap VM) are covered by trial credits.

### 1.3 Legal, Terms of Service & Anti-Bot Risk
- Our scraper uses `curl_cffi` Chrome TLS impersonation because plain `httpx` hits Cloudflare `429` (`__cf_bm`) on Workday pods such as `wd5`.
- Before monetizing or commercializing:
  1. Review **Workday's** and target employers' Terms of Service and applicable scraping law in your operating jurisdiction; obtain legal advice before commercial launch.
  2. Respect conservative rate limits and back off immediately on `429`/`403`/`503`/maintenance redirects.
  3. Publish a clear contact/removal email and honor employer opt-out/delisting requests promptly.
  4. Prioritize **official public job-board APIs** (`Greenhouse`, `Lever`, `Ashby`) early to reduce dependence on Workday endpoints.

---

## 2. Verified Baseline Corpus (`Phase 0` Complete)

Collected and live-validated by [`workday_discovery`](workday_discovery/) into [`data/workday.db`](data/workday.db) and [`data/active_portals.json`](data/active_portals.json) (`22 passed in 0.95s`):

| Inventory Metric | Verified Value | Notes |
|---|---:|---|
| **Total portals checked** | **12,459** | 100% live-probed against CXS `/jobs` |
| **Raw `active` portals** | **8,365** | `7,143` with `>0` jobs + `1,222` empty (`4,094` `invalid`, `0` unverified) |
| **Deduplicated `(tenant, site_id)` boards** | **8,221** | Removes `144` exact `myworkdaysite`/`myworkdayjobs` mirrors |
| **Deduplicated boards with `> 0` jobs** | **7,011** | `7,011 + 1,210 = 8,221` *(corrected from v1 typo)* |
| **Deduplicated boards with `0` jobs** | **1,210** | `14.7%` of fleet |
| **Unique companies (`tenant`)** | **4,400** | **`1,226` tenants (`27.9%`) have multiple boards** (e.g., `ensign`: `320`, `volarisgroup`: `83`, `pennant`: `82`, `talentmanagementsolution`: `80`, `equinix`: `47`) |
| **Active portals with `company_name`** | **6,148** | Remaining fall back to normalized `tenant` |
| **Total open jobs (deduplicated)** | **1,109,480** | `1,155,561` pre-dedup across `8,365` portals |
| **Total list pages (`limit=20`)** | **60,524** | `4,178` boards `>20` jobs account for `56,481` GC pages |

**Board Size Distribution (`8,221` unique boards):**
- `0` jobs: `1,210` (`14.7%`) | `1–20` jobs: `2,833` (`34.5%`) -> **`4,043` boards (`49.2%`) finish in 1 `POST`**
- `21–100`: `2,326` (`28.3%`) | `101–500`: `1,353` (`16.5%`) | `501–2,000`: `472` (`5.7%`) | `>2,000`: `27` (`0.3%`)

**Pod Skew (`8,221` unique boards):**
- **`wd1`:** `2,990` boards (`36.4%`), `20,319` GC pages (`>20` jobs), `21,937` total pages
- **`wd3`:** `1,758` boards (`21.4%`), `9,970` GC pages, `10,927` total pages
- **`wd5`:** `1,547` boards (`18.8%`), `14,683` GC pages, `15,316` total pages
- **All other pods:** `1,926` boards (`23.4%`), `11,509` GC pages, `12,344` total pages
- **`wd1 + wd3 + wd5` = `76.6%` of boards / `79.6%` of all list pages.**

---

## 3. Empirical Protocol & Go/No-Go Rate-Limit Gate

### 3.1 Workday CXS List Endpoint (`POST`)
- **URL:** `POST https://{host}/wday/cxs/{tenant}/{site_id}/jobs`
- **Headers:** `Accept: application/json`, `Content-Type: application/json`, `Origin: https://{host}`
- **Body:** `{"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}`
- **Observed constraints:**
  - `limit` hard-capped at **`20`** (`50`/`100` -> `HTTP 400`).
  - `offset` succeeded up to **`19440`** on `oreillyauto` (`total=19461`); keep `appliedFacets` splitting fallback for any tenant enforcing a lower offset ceiling.
  - Default sort (`searchText=""`) returned newest-first (`Posted Today`/`Yesterday` -> `Posted 30+ Days Ago`) on `3m.wd1`, `bpinternational.wd3`, `harris.wd108`, `papedawson.wd12`, `sibelco.wd502`.
  - `allow_redirects=False` mandatory to detect Workday `302`/`303` maintenance redirects (`community.workday.com/maintenance-page`, `/wday/drs/outage`).
  - Average `base_url` length is `53.8` chars; `redirect_url = f"{base_url}{externalPath}"` verified identical to `externalUrl` across `myworkdayjobs` pod, podless, and `myworkdaysite` portals.

### 3.2 Mandatory 48–72 Hour Soak Test Gate (Before Full Buildout)
Previous evidence (`15` requests at `0.35s/pod` on `wd5` returning `200`, vs `23/30` `429` at `10.22 req/s` on `wd1`) **suggests** per-pod isolation, but does **not** prove sustained 24/7 capacity from a GCP datacenter IP against `wd1`.

- **Gate Requirement:** Run a **48–72 hour soak test directly from the `GCP e2-micro` VM** (Standard Tier enabled) before committing to production scheduling:
  1. Ramp `wd1`, `wd3`, `wd5` independently across `0.5 -> 1.0 -> 1.5 -> 2.0 req/s`.
  2. Measure: `429`/`403` rate, p50/p95 RTT, maintenance redirect frequency, `e2-micro` CPU credit balance, RSS memory, and **actual billed outbound bytes per request**.
  3. **Pass criteria:** `< 0.5%` `429`/`403` rate, stable CPU credits, and measured sustainable `wd1` ceiling `>= 1.2 req/s` (if lower, lower poll budgets proportionally or evaluate 1–2 non-hyperscaler egress IPs).

---

## 4. Updated Egress & Scheduling Math (Fixing v1 Overcommit)

### 4.1 Why v1 Failed on Egress & `wd1`
- Under v1's size-based intervals (`T1=5–8m`, `T2=30–45m`, `T3=2–4h`, `T4=12–24h`, `GC=12–24h`):
  - **All pods combined:** **`5.58 req/s` (`14.5M/mo`)** at slowest bounds to **`9.19 req/s` (`23.8M/mo`)** at fastest bounds!
  - At `~1–2 KB` outbound per request (TLS handshakes, HTTP headers, JSON body, TCP ACKs), that is **`~15–45 GB/month`** — **15x–45x over Premium Tier's `1 GiB` limit**, but comfortably **under Standard Tier's `200 GiB/month` free egress**!
  - **`wd1` alone:** **`1.90 req/s`** (slowest) to **`3.14 req/s`** (fastest), and `T1` (`629` boards `>100` jobs) alone at 5m = **`2.10 req/s`** — leaving **zero headroom** (worse once adding `<=100`-job boards that posted recently).

### 4.2 Fix: Velocity-Based EWMA Scheduling + Hard Per-Pod Rate Cap
Never assign poll intervals by `job_count`. A `500`-job retail board posting twice a week wastes quota at `5m`, while a `30`-job startup posting daily needs frequent checks.

1. **Track Observed Posting Velocity (`ewma_posts_per_day`) per board in local SQLite.**
2. **Hard Global Per-Pod Token Bucket (`pod_budget_rps`):**
   - Set conservatively from the 48–72h soak test (e.g., initial starting budget **`wd1: 1.0–1.5 req/s`**, **`wd3/wd5: 1.0–1.5 req/s`**, smaller pods `0.5–1.0 req/s`), reserving **~`25%` of each pod's budget for GC + optional detail calls** and **`75%` for Head-Poll**.
3. **Target Velocity Bands (Dynamically Stretched if a Pod Approaches Budget):**
   - **High Velocity (`>= 2` new jobs/day):** target `10–20 min`
   - **Active (`1–7` new jobs/week):** target `45–90 min`
   - **Slow (`< 1` new job/week):** target `4–8 hours`
   - **Dormant (`0` jobs or `0` posts in 30d):** target `12–24 hours` (auto-promotes on first new job)
4. **Full Reconciliation GC Budget:** Spread `56,481` `>20`-job GC pages across **`24–48 hours`** (`~0.33–0.65 req/s` total across all pods; `wd1`'s `20,319` pages over `24h` = **`0.24 req/s`**, over `48h` = **`0.12 req/s`**).

---

## 5. System Architecture & Vendor Choices

### 5.1 Updated Architecture Diagram

```
   [Workday (8,221)]  [Phase 2: Greenhouse / Lever / Ashby]  [Later: Oracle / SF]
                            \              |              /
                             v             v             v
+---------------------------------------------------------------------------------+
| 1. SCRAPER NODE: GCP e2-micro (Standard Network Tier: 200 GiB/mo free egress!)  |
|    - Python 3.13 (asyncio + curl_cffi, allow_redirects=False)                   |
|    - Hard per-(egress_ip, cluster_bucket) token buckets + 429 cooldowns         |
|    - Local SQLite State (~40-60 MB on disk):                                    |
|      * ALL known active external_path hashes per board (not just top 20!)       |
|      * miss_count per job (2-miss GC confirmation lives locally -> 0 cloud RU!) |
|      * EWMA posting velocity + board schedule + last_full_gc_at                 |
|    - Loops: (1) Velocity Head-Poll  (2) Optional new-job metadata GET           |
|             (3) 24-48h Safe GC      (4) 14d Retention Pruner + Weekly Discovery |
+---------------------------------------------------------+-----------------------+
                                                          | State-transition writes ONLY
                                                          | (open / close / reopen / edit)
                                                          v
+---------------------------------------------------------------------------------+
| 2. REMOTE DATABASE (via RemoteStore abstraction — ~1.0-1.3 GB realistic w/ FTS) |
|    - Primary: Turso Free (5 GB / 500M rows read / 10M written)                  |
|      * Caveat: Supabase announced acquiring Turso (Oct 2, 2026) -> keep         |
|        RemoteStore swappable to CockroachDB Basic (10 GiB) or self-hosted       |
|        Postgres/libSQL                                                          |
|    - Precomputed counters table (`stats_cache`, `companies.open_job_count`)     |
|    - `sort_at` separates bootstrap rows from live post-launch discoveries       |
+---------------------------------------------------------+-----------------------+
                                                          | Cached read queries
                                                          v
+---------------------------------------------------------------------------------+
| 3. CLOUDFLARE WORKERS (Frontend + API + CDN Edge Cache)                         |
|    - Next.js SSR via `vinext` (preferred for greenfield) or OpenNext            |
|      (`@opennextjs/cloudflare`) on Workers — NOT legacy next-on-pages!          |
|    - (Static-only export alternative: Cloudflare Pages / Workers Static Assets) |
|    - Edge Cache API (60-300s) on top searches, home feed, company counts        |
|    - Derives redirect_url = boards.base_url + jobs.external_path at read time   |
+---------------------------------------------------------------------------------+
```

### 5.2 Key Vendor Updates (Verified Late 2026)
- **Turso / Supabase Acquisition:** On **October 2, 2026**, Supabase announced acquiring Turso (both stated platforms continue operating separately for now). Keep `RemoteStore` cleanly abstracted so switching from `TursoStore` to `CockroachStore` / Postgres requires zero changes to scrapers or business logic.
- **Cloudflare Next.js Deployment:** Legacy `@cloudflare/next-on-pages` is superseded. For SSR Next.js on **Cloudflare Workers**, Cloudflare now recommends **`vinext`** (Vite-based Next.js API reimplementation for greenfield apps) or **`@opennextjs/cloudflare` (OpenNext)** for standard Next.js builds. Use Cloudflare Pages / Workers Static Assets only for 100% static exports.

---

## 6. Database Schema & Realistic Sizing (`~1.0–1.3 GB`)

### 6.1 Realistic Storage Estimate (Corrected from v1)
- `1,109,480` active jobs × ~`250–350 B` row payload (deriving `redirect_url` instead of storing it saves **`~120–150 MB`**!) ≈ `~300–400 MB` raw table.
- Primary key + `UNIQUE(board_id, external_path)` + `dedup_key` + sort/filter B-tree indexes + `FTS5` inverted index (`title`, `company_name`, `locations_text`, `tags_text`) + SQLite/WAL page overhead ≈ **`~700–900 MB`**.
- **Realistic total:** **`~1.0–1.3 GB`** *(fits **Turso `5 GB`** and **CockroachDB `10 GiB`** comfortably; **too tight for Neon `1 GB`**)*.

### 6.2 Core Tables

```sql
CREATE TABLE companies (
    id              TEXT PRIMARY KEY,
    canonical_name  TEXT NOT NULL,
    domain          TEXT,
    slug            TEXT NOT NULL UNIQUE,
    logo_url        TEXT,
    open_job_count  INTEGER NOT NULL DEFAULT 0,   -- precomputed; avoids COUNT(*) scans!
    created_at      TEXT NOT NULL
);

CREATE TABLE boards (
    id               TEXT PRIMARY KEY,            -- "{ats_type}:{tenant}:{site_id}"
    company_id       TEXT NOT NULL REFERENCES companies(id),
    ats_type         TEXT NOT NULL,               -- 'workday' | 'greenhouse' | 'lever' | 'ashby' | ...
    cluster_bucket   TEXT NOT NULL,               -- 'workday:wd1', 'greenhouse:api', etc.
    host             TEXT NOT NULL,
    tenant           TEXT NOT NULL,
    site_id          TEXT NOT NULL,
    base_url         TEXT NOT NULL,               -- redirect_url derived as base_url || external_path
    config_json      TEXT NOT NULL,               -- cxs_url / API params
    last_job_count   INTEGER NOT NULL DEFAULT 0,
    last_polled_at   TEXT,
    last_full_gc_at  TEXT,                        -- tracked PER BOARD (saves millions of writes!)
    status           TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE jobs (
    id               TEXT PRIMARY KEY,            -- sha256("{board_id}:{external_path}")[:24]
    board_id         TEXT NOT NULL REFERENCES boards(id),
    company_id       TEXT NOT NULL REFERENCES companies(id),
    ats_type         TEXT NOT NULL,
    external_path    TEXT NOT NULL,
    external_req_id  TEXT,
    dedup_key        TEXT,                        -- sha256("{lower(tenant)}|{lower(req_id)}") when req_id present
    title            TEXT NOT NULL,
    company_name     TEXT NOT NULL,
    locations_text   TEXT,
    additional_locs  TEXT,                        -- JSON array when hydrated post-bootstrap
    country_code     TEXT,                        -- ISO alpha2Code when hydrated post-bootstrap
    remote_type      TEXT NOT NULL DEFAULT 'unknown',
    time_type        TEXT,
    tags_text        TEXT NOT NULL DEFAULT '',
    posted_label     TEXT,
    posted_approx_at TEXT,                        -- derived from postedOn / detail startDate
    is_bootstrap     INTEGER NOT NULL DEFAULT 0,  -- 1 = seeded during initial bootstrap; 0 = live discovery
    sort_at          TEXT NOT NULL,               -- posted_approx_at (bootstrap) OR first_seen_at (live)
    is_active        INTEGER NOT NULL DEFAULT 1,
    first_seen_at    TEXT NOT NULL,               -- UTC discovery timestamp
    closed_at        TEXT,                        -- NO last_seen_at on jobs table!
    UNIQUE(board_id, external_path)
);

-- Precomputed global counters (eliminates full-table COUNT(*) scans on home/stats pages)
CREATE TABLE stats_cache (
    metric_key TEXT PRIMARY KEY,
    value_int  INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
```

### 6.3 Turso Quota Hygiene Rules (Preventing `BLOCKED` Hard Stops)
Turso Free allows **`500M` rows read (rows *scanned*, not returned!)** and **`10M` rows written/mo** — and returns **`BLOCKED`** errors when exceeded:

1. **Zero Heartbeat Writes on `jobs`:** No `last_seen_at` column on `jobs` (updating `1.11M` rows daily would be `~33M writes/mo`!). Track `last_full_gc_at` on `boards`, and write to `jobs` **only on actual state changes**:
   - New job opened (`INSERT`)
   - Job closed after 2 consecutive GC misses (`UPDATE is_active = 0, closed_at = ...`)
   - Job reopened or title/location/country metadata enriched (`UPDATE` only when hash changed)
2. **Precompute All Counts:** Update `companies.open_job_count`, `boards.last_job_count`, and `stats_cache` incrementally during batch flushes; **never** run `SELECT COUNT(*) FROM jobs`.
3. **Protect Read Quota From Broad Searches:**
   - Default feed (`sort_at DESC`) uses covering/ordered index `(is_active, sort_at DESC, id DESC)` with strict cursor pagination (`LIMIT 20`).
   - On FTS5 keyword queries (e.g. `"manager"` matching `100k+` rows): rank/limit FTS candidates **without** unbounded `ORDER BY sort_at` across all `100k` matches (either use FTS5 `bm25` top-`K` window, cap candidate window, or restrict broad terms to recent `sort_at >= 30d`).
   - **Aggressive Edge Caching:** Cache `/`, `/api/stats`, `/api/companies`, and common search queries (`q`, `country`, `remote`) in Cloudflare Workers Cache API for **`60–300s`** (longer for cold queries/companies).
   - Enable query-cost logging (`rows_read` / `rows_written` from libSQL response metadata) and alert at **50% / 75%** monthly quota so you never hit a surprise `BLOCKED` outage (upgrade path: Turso Developer `$4.99/mo`).

---

## 7. Correctness Algorithms (Local SQLite + 3-Loop Engine)

### 7.1 Local SQLite Cache on `e2-micro` (`~40–60 MB` Disk)
Stores the **full known active path set** — NOT just the top 20:
- `known_jobs(board_id TEXT, path_hash BLOB(16), miss_count INTEGER DEFAULT 0, PRIMARY KEY(board_id, path_hash))`
  - `1.11M × ~40 B` (with PK index) ≈ **`~45–60 MB`** total on disk — zero cloud reads for diffing!
- `board_state(board_id, cluster_bucket, ewma_posts_per_day, next_poll_at, last_full_gc_at, last_total, consecutive_errors)`
- `cluster_cooldown(cluster_bucket, cooldown_until, current_rps)`

### 7.2 Loop 1 — Velocity-Based Head-Poll (Fixes False-New & Missed-New Bugs)
1. Fetch `offset=0, limit=20`.
2. Check every returned `externalPath` against **ALL known hashes** for that `board_id` in `known_jobs` (**fixes false `"new"` jobs when a top-20 job closes and #21 shifts up!**).
3. Emit any unseen items as `new` (`is_bootstrap=0, sort_at=first_seen_at`), insert into `known_jobs` (`miss_count=0`), and optionally enqueue metadata-only detail `GET`.
4. **Pagination Stop Rule:** Do **NOT** stop at the first known path (**fixes missed new jobs sitting under a reposted/pinned top job!**). Continue to `offset=20, 40...` until **an entire page of 20 items consists solely of already-known paths** (or hits `max_head_pages = 5`, leaving larger bursts for GC).

### 7.3 Loop 2 — Safe Reconciliation GC (Fixes False Closures & Catches Missed Inserts)
1. Spread full `0..total` pagination across `24–48h` for `>20`-job boards (`<=20`-job boards get full coverage from Loop 1).
2. **Abort rule:** If **any** page returns `302/303` maintenance, `429`, `5xx`, timeout, OR `abs(len(fetched) - reported_total) > max(5, 0.05 * reported_total)`, abort GC for that board without incrementing `miss_count`.
3. **Also insert unseen jobs:** Any `externalPath` discovered during GC that isn't in `known_jobs` gets emitted as a new job (backstop for bursts > `max_head_pages`!).
4. **2-Strike Closure Rule (fixes page-shifting false closures!):**
   - For every path in `known_jobs` **present** in the clean sweep -> reset `miss_count = 0` (only write locally if it was `>0`).
   - For every path **missing** from the clean sweep -> increment `miss_count += 1` locally.
   - **Only when `miss_count >= 2`** (two consecutive clean full sweeps missed it): delete from `known_jobs` and emit remote `UPDATE jobs SET is_active = 0, closed_at = NOW()`.

### 7.4 Cross-Board Requisition Deduplication
Because `1,226` tenants (`27.9%`) operate multiple Workday boards (`ensign`: `320` boards!), compute:
- `dedup_key = sha256(f"{tenant.lower()}|{req_id.lower()}")` whenever `external_req_id` is non-empty.
- On the API/UI layer, collapse identical `dedup_key` postings into a single listing card (preferring shortest/primary site or showing `"Also listed on N sites"`).

### 7.5 Bootstrap Launch Ordering (`sort_at` + `is_bootstrap`)
- During initial bootstrap (`60,524` `POST`s): set **`is_bootstrap = 1`** and **`sort_at = posted_approx_at`** (parsed from `postedOn`, mapping `"Posted 30+ Days Ago"` to `bootstrap_date - 45d` so stale jobs sit behind recent postings!).
- After bootstrap flips live: set **`is_bootstrap = 0`** and **`sort_at = first_seen_at`** so newly posted live jobs rise straight to the top of `/` immediately.

### 7.6 Loop 3 — Retention Pruner & Weekly Discovery
- Daily: `DELETE FROM jobs WHERE is_active = 0 AND closed_at < NOW() - 14 days` (keeps storage stable near **`~1.0–1.3 GB`**).
- Weekly: Run [`workday_discovery`](workday_discovery/) incrementally to add newly launched boards and deactivate dead `404`/`422` boards.

---

## 8. Multi-ATS Expansion Order (Public APIs First!)

Keep the slim `BaseAtsConnector` plugin interface (`cluster_bucket`, `fetch_head_page`, `iter_all_pages`, optional `fetch_metadata_detail`) and build connectors in **ROI / simplicity order**:

1. **Workday (`workday.py`)** — Already discovered (`8,221` unique boards); validate via 48–72h VM soak test.
2. **Greenhouse (`greenhouse.py`)** — Official public JSON board API (`boards-api.greenhouse.io/v1/boards/{token}/jobs`), no TLS impersonation, clean ISO `updated_at` & locations, instant diversification.
3. **Lever (`lever.py`)** — Official public JSON API (`api.lever.co/v0/postings/{company}`), clean categories/locations/timestamps.
4. **Ashby (`ashby.py`)** — Official public posting API (`api.ashbyhq.com/posting-api/job-board/{name}`), strong tech/startup coverage with clean remote/location flags.
5. **Oracle Cloud HCM (`oracle_hcm.py`)** — Later phase (`/hcmRestApi/.../recruitingCEJobRequisitions`), stricter Akamai/WAF handling.
6. **SAP SuccessFactors (`successfactors.py`)** — Later phase (varies per DC/corporate customization; hardest WAF/HTML parity).

---

## 9. Phased Implementation Roadmap (with Mandatory Go/No-Go Gate)

### Phase 0.5 — VM Network & 48–72h Soak Test Gate *(Must Pass First)*
- [ ] Provision `GCP e2-micro` (`us-central1`/`us-west1`/`us-east1`), explicitly set **Standard Network Tier (`200 GiB/mo` free egress)**, `30 GB` Standard HDD, `2 GB` swapfile, and confirm billing alerts (`$1`, `$5`, `$10`, including `$3.65/mo` IPv4 visibility).
- [ ] Run a minimal **48–72 hour soak script** ramping `wd1`, `wd3`, `wd5` across `0.5 -> 1.0 -> 1.5 -> 2.0 req/s` from the VM.
- [ ] Record real sustainable per-pod `req/s`, `429`/`403` rate, CPU credit curve, and measured outbound bytes/request. Lock `pod_budget_rps` from real data.

### Phase 1 — Core `aggregator/` Package & Tests
- [ ] Scaffold `aggregator/` alongside [`workday_discovery/`](workday_discovery/) with `BaseAtsConnector`, `WorkdayConnector` (full-page-known stop rule, `allow_redirects=False`, `appliedFacets` fallback, optional metadata-only detail GET discarding JD), `LocalCacheStore` (ALL known path hashes, `miss_count`, EWMA velocity scheduler), and `RemoteStore` (`TursoStore` primary + `CockroachStore` adapter).
- [ ] Write `pytest` tests verifying: false-new prevention on top-20 eviction, pinned-repost pagination continuation, 2-strike GC closure & maintenance abort, `dedup_key` grouping, `is_bootstrap`/`sort_at` separation, and zero heartbeat writes to `jobs`.

### Phase 2 — Bootstrap Sweep (`60,524` List `POST`s, `0` Detail `GET`s)
- [ ] Provision **Turso Free** (`5 GB`; verify `RemoteStore` portability) and apply DDL + `FTS5` + `stats_cache`.
- [ ] Execute initial `60,524`-POST bootstrap from [`data/active_portals.json`](data/active_portals.json) (using `$300` trial VM or local PC), tagging `is_bootstrap = 1`, `sort_at = posted_approx_at`, and seeding `local_cache.db` with all `1.11M` known path hashes.
- [ ] Verify real DB size (`target ~1.0–1.3 GB`), `EXPLAIN QUERY PLAN` on search queries, and `rows_read` per query before opening traffic.

### Phase 3 — Production Daemon on `GCP e2-micro`
- [ ] Deploy systemd daemon running velocity-based Head-Poll + optional metadata-only detail GET for new jobs + 24–48h 2-strike GC + 14-day retention pruner.
- [ ] Add quota monitoring (`rows_read`, `rows_written`, storage bytes, `429` rate, egress bytes).

### Phase 4 — Cloudflare Workers Frontend & API
- [ ] Build Next.js UI + API targeting **Cloudflare Workers** via **`vinext`** (or **`@opennextjs/cloudflare`**) — deriving `redirect_url = boards.base_url + jobs.external_path` on read, capping broad FTS scans, and edge-caching hot queries (`60–300s`).
- [ ] Launch acquisition features: `/companies/[slug]` pages across `4,400+` employers, "Just Posted" live feed (`sort_at DESC`), RSS/JSON feeds, saved-search alerts, and opt-out/contact page.

### Phase 5 — Public-API ATS Expansion & Legal Readiness
- [ ] Add **Greenhouse**, **Lever**, and **Ashby** connectors + discovery pipelines first.
- [ ] Obtain legal/ToS review before monetization; add **Oracle HCM** and **SuccessFactors** afterward.
