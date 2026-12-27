import {
  collapseDuplicateRequisitions,
  countryCodeToFtsClause,
  decodeCursor,
  deriveRedirectUrl,
  encodeCursor,
  escapeXml,
  isAllowedWorkdayLogoBaseUrl,
  isBroadSingleTokenQuery,
  sanitizeFtsQuery,
  sniffImageContentType,
} from "./query.ts";
import { tursoQuery, type SqlArg, type SqlRow } from "./turso.ts";
import type { CompanyDto, Env, JobCardDto } from "./types.ts";

function corsHeaders(env: Env): HeadersInit {
  return {
    "Access-Control-Allow-Origin": env.ALLOWED_ORIGIN || "*",
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
  };
}

function jsonResponse(body: unknown, env: Env, status = 200, maxAge = 60): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": status === 200 ? `public, max-age=${maxAge}, s-maxage=${maxAge}` : "no-store",
      ...corsHeaders(env),
    },
  });
}

function rowToJobCard(row: SqlRow): JobCardDto {
  let addLocs: string[] = [];
  if (typeof row.additional_locs === "string" && row.additional_locs.startsWith("[")) {
    try {
      const parsed = JSON.parse(row.additional_locs);
      if (Array.isArray(parsed)) addLocs = parsed.map(String);
    } catch {
      addLocs = [];
    }
  }
  const tags = typeof row.tags_text === "string" && row.tags_text.trim()
    ? row.tags_text.trim().split(/\s+/)
    : [];
  const baseUrl = String(row.base_url || "");
  const extPath = String(row.external_path || "");
  return {
    id: String(row.id),
    board_id: String(row.board_id),
    company_id: String(row.company_id),
    company_slug: String(row.company_slug || ""),
    company_name: String(row.company_name || ""),
    ats_type: String(row.ats_type || "workday"),
    title: String(row.title || ""),
    locations_text: row.locations_text ? String(row.locations_text) : null,
    additional_locs: addLocs,
    country_code: row.country_code ? String(row.country_code) : null,
    remote_type: String(row.remote_type || "unknown"),
    time_type: row.time_type ? String(row.time_type) : null,
    tags,
    external_req_id: row.external_req_id ? String(row.external_req_id) : null,
    dedup_key: row.dedup_key ? String(row.dedup_key) : null,
    also_listed_count: 0,
    redirect_url: deriveRedirectUrl(baseUrl, extPath),
    posted_label: row.posted_label ? String(row.posted_label) : null,
    posted_approx_at: row.posted_approx_at ? String(row.posted_approx_at) : null,
    sort_at: String(row.sort_at || ""),
    first_seen_at: String(row.first_seen_at || ""),
    is_bootstrap: Number(row.is_bootstrap || 0) === 1,
  };
}

function sinceToIso(since: string | null): string | null {
  if (!since) return null;
  const now = Date.now();
  const map: Record<string, number> = {
    "1h": 3600_000,
    "24h": 86_400_000,
    "7d": 7 * 86_400_000,
    "30d": 30 * 86_400_000,
  };
  const ms = map[since.toLowerCase()];
  if (!ms) return null;
  return new Date(now - ms).toISOString().replace(/\.\d+Z$/, "Z");
}

async function handleJobs(url: URL, env: Env): Promise<Response> {
  const limit = Math.min(Math.max(Number(url.searchParams.get("limit") || 20), 1), 50);
  const rawQ = url.searchParams.get("q");
  const fts = sanitizeFtsQuery(rawQ);
  const country = url.searchParams.get("country")?.trim().toUpperCase() || null;
  const countryFts = countryCodeToFtsClause(country);
  const remote = url.searchParams.get("remote")?.trim().toLowerCase() || null;
  const timeType = url.searchParams.get("timeType")?.trim() || null;
  const company = url.searchParams.get("company")?.trim().toLowerCase() || null;
  const ats = url.searchParams.get("ats")?.trim().toLowerCase() || null;
  const tag = url.searchParams.get("tag")?.trim().toLowerCase().replace(/[^a-z0-9_]+/g, "") || null;
  const sinceParam = url.searchParams.get("since");
  let sinceIso = sinceToIso(sinceParam);
  const cursor = decodeCursor(url.searchParams.get("cursor"));

  // Turso quota guard: constrain broad single-token free-text searches to last 30 days by default
  if (fts && isBroadSingleTokenQuery(rawQ) && !sinceIso && !company && !country) {
    sinceIso = sinceToIso("30d");
  }

  const ftsParts: string[] = [];
  if (fts) ftsParts.push(`(${fts})`);
  if (countryFts) ftsParts.push(countryFts);
  if (tag) ftsParts.push(`tags_text : "${tag}"`);

  const where: string[] = ["j.is_active = 1"];
  const args: SqlArg[] = [];
  let ctePrefix = "";
  let fromClause =
    "FROM jobs j JOIN boards b ON b.id = j.board_id JOIN companies c ON c.id = j.company_id";

  if (ftsParts.length > 0) {
    // Materialize the newest 400 matching FTS rowids and force CROSS JOIN so SQLite
    // looks up jobs by integer primary key instead of scanning idx_jobs_active_sort.
    ctePrefix =
      "WITH f AS MATERIALIZED (" +
      "SELECT rowid FROM jobs_fts WHERE jobs_fts MATCH ? ORDER BY rowid DESC LIMIT 400" +
      ") ";
    fromClause =
      "FROM f " +
      "CROSS JOIN jobs j ON j.rowid = f.rowid " +
      "CROSS JOIN boards b ON b.id = j.board_id " +
      "CROSS JOIN companies c ON c.id = j.company_id";
    args.push(ftsParts.join(" AND "));
  }

  if (country && !countryFts) {
    where.push("j.country_code = ?");
    args.push(country);
  }
  if (remote && ["remote", "hybrid", "onsite"].includes(remote)) {
    where.push("j.remote_type = ?");
    args.push(remote);
  }
  if (timeType) {
    where.push("lower(j.time_type) LIKE ?");
    args.push(`%${timeType.toLowerCase()}%`);
  }
  if (company) {
    where.push("c.slug = ?");
    args.push(company);
  }
  if (ats) {
    where.push("j.ats_type = ?");
    args.push(ats);
  }
  if (sinceIso) {
    where.push("j.sort_at >= ?");
    args.push(sinceIso);
  }
  if (cursor) {
    where.push("(j.sort_at < ? OR (j.sort_at = ? AND j.id < ?))");
    args.push(cursor.s, cursor.s, cursor.i);
  }

  // Fetch limit + 10 so cross-board requisition deduplication still fills pages smoothly
  const fetchLimit = limit + 11;
  args.push(fetchLimit);

  const sql = `
    ${ctePrefix}SELECT j.id, j.board_id, j.company_id, c.slug AS company_slug, j.company_name,
           j.ats_type, j.external_path, j.external_req_id, j.dedup_key,
           j.title, j.locations_text, j.additional_locs, j.country_code,
           j.remote_type, j.time_type, j.tags_text, j.posted_label,
           j.posted_approx_at, j.is_bootstrap, j.sort_at, j.first_seen_at,
           b.base_url
    ${fromClause}
    WHERE ${where.join(" AND ")}
    ORDER BY j.sort_at DESC, j.id DESC
    LIMIT ?
  `;

  const { rows, rowsRead } = await tursoQuery(env.TURSO_DATABASE_URL, env.TURSO_AUTH_TOKEN, sql, args);
  const rawJobs = rows.map(rowToJobCard);
  const hasMore = rawJobs.length > limit;
  const pageRaw = rawJobs.slice(0, limit);
  const deduped = collapseDuplicateRequisitions(pageRaw);
  const last = pageRaw[pageRaw.length - 1];
  const nextCursor = hasMore && last ? encodeCursor({ s: last.sort_at, i: last.id }) : null;

  return jsonResponse(
    {
      jobs: deduped,
      nextCursor,
      hasMore,
      meta: {
        rowsRead,
        broadSearchWindowApplied: Boolean(fts && isBroadSingleTokenQuery(rawQ) && !sinceParam && !company),
      },
    },
    env,
    200,
    60
  );
}

async function handleCompanies(url: URL, env: Env): Promise<Response> {
  const limit = Math.min(Math.max(Number(url.searchParams.get("limit") || 40), 1), 100);
  const q = url.searchParams.get("q")?.trim().toLowerCase() || "";
  const sql = q
    ? "SELECT id, canonical_name, slug, domain, logo_url, open_job_count FROM companies WHERE lower(canonical_name) LIKE ? ORDER BY open_job_count DESC LIMIT ?"
    : "SELECT id, canonical_name, slug, domain, logo_url, open_job_count FROM companies WHERE open_job_count > 0 ORDER BY open_job_count DESC LIMIT ?";
  const args: SqlArg[] = q ? [`%${q}%`, limit] : [limit];
  const { rows } = await tursoQuery(env.TURSO_DATABASE_URL, env.TURSO_AUTH_TOKEN, sql, args);
  const companies: CompanyDto[] = rows.map((r) => ({
    id: String(r.id),
    name: String(r.canonical_name || ""),
    slug: String(r.slug || ""),
    domain: r.domain ? String(r.domain) : null,
    logo_url: r.logo_url ? String(r.logo_url) : null,
    open_job_count: Number(r.open_job_count || 0),
  }));
  return jsonResponse({ companies }, env, 200, 180);
}

async function handleCompanyDetail(slug: string, env: Env): Promise<Response> {
  const { rows: coRows } = await tursoQuery(
    env.TURSO_DATABASE_URL,
    env.TURSO_AUTH_TOKEN,
    "SELECT id, canonical_name, slug, domain, logo_url, open_job_count FROM companies WHERE slug = ? LIMIT 1",
    [slug.toLowerCase()]
  );
  if (!coRows.length) return jsonResponse({ error: "Company not found" }, env, 404, 0);
  const co = coRows[0];
  const { rows: boards } = await tursoQuery(
    env.TURSO_DATABASE_URL,
    env.TURSO_AUTH_TOKEN,
    "SELECT id, ats_type, host, site_id, base_url, last_job_count FROM boards WHERE company_id = ? AND status = 'active' ORDER BY last_job_count DESC",
    [String(co.id)]
  );
  return jsonResponse(
    {
      company: {
        id: String(co.id),
        name: String(co.canonical_name || ""),
        slug: String(co.slug || ""),
        domain: co.domain ? String(co.domain) : null,
        logo_url: co.logo_url ? String(co.logo_url) : null,
        open_job_count: Number(co.open_job_count || 0),
      },
      boards,
    },
    env,
    200,
    180
  );
}

async function handleStats(env: Env): Promise<Response> {
  // Always read precomputed counters — zero COUNT(*) scans against jobs table
  const { rows } = await tursoQuery(
    env.TURSO_DATABASE_URL,
    env.TURSO_AUTH_TOKEN,
    "SELECT metric_key, value_int, updated_at FROM stats_cache"
  );
  const stats: Record<string, number> = {};
  let updatedAt: string | null = null;
  for (const r of rows) {
    stats[String(r.metric_key)] = Number(r.value_int || 0);
    if (r.updated_at && (!updatedAt || String(r.updated_at) > updatedAt)) {
      updatedAt = String(r.updated_at);
    }
  }
  return jsonResponse({ stats, updatedAt }, env, 200, 180);
}

async function handleCompanyLogo(slug: string, env: Env): Promise<Response> {
  const cleanSlug = slug.trim().toLowerCase();
  if (!cleanSlug || cleanSlug.length > 120) {
    return new Response("Not found", { status: 404, headers: { "Cache-Control": "public, max-age=86400", ...corsHeaders(env) } });
  }
  const { rows } = await tursoQuery(
    env.TURSO_DATABASE_URL,
    env.TURSO_AUTH_TOKEN,
    "SELECT b.base_url FROM companies c JOIN boards b ON b.company_id = c.id " +
      "WHERE c.slug = ? AND b.ats_type = 'workday' AND b.status = 'active' " +
      "ORDER BY b.last_job_count DESC LIMIT 1",
    [cleanSlug]
  );
  const baseUrl = rows.length ? String(rows[0].base_url || "") : "";
  if (!baseUrl || !isAllowedWorkdayLogoBaseUrl(baseUrl)) {
    return new Response("Not found", {
      status: 404,
      headers: { "Cache-Control": "public, max-age=86400, s-maxage=86400", ...corsHeaders(env) },
    });
  }

  const logoUrl = `${baseUrl.replace(/\/+$/, "")}/assets/logo`;
  const upstream = await fetch(logoUrl, {
    redirect: "follow",
    signal: AbortSignal.timeout(5000),
    headers: {
      Accept: "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
      "User-Agent":
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
      Referer: baseUrl,
    },
  });
  if (!upstream.ok) {
    const ttl = upstream.status === 404 ? 86400 : 300;
    return new Response("Logo unavailable", {
      status: 404,
      headers: {
        "X-Upstream-Status": String(upstream.status),
        "Cache-Control": `public, max-age=${ttl}, s-maxage=${ttl}`,
        ...corsHeaders(env),
      },
    });
  }
  const contentLength = Number(upstream.headers.get("content-length") || "0");
  if (contentLength > 2_000_000) {
    return new Response("Logo too large", {
      status: 404,
      headers: { "Cache-Control": "public, max-age=86400, s-maxage=86400", ...corsHeaders(env) },
    });
  }
  const buf = new Uint8Array(await upstream.arrayBuffer());
  if (buf.byteLength === 0 || buf.byteLength > 2_000_000) {
    return new Response("Logo invalid size", {
      status: 404,
      headers: { "Cache-Control": "public, max-age=86400, s-maxage=86400", ...corsHeaders(env) },
    });
  }
  const mime = sniffImageContentType(buf);
  if (!mime) {
    return new Response("Unsupported logo format", {
      status: 404,
      headers: { "Cache-Control": "public, max-age=86400, s-maxage=86400", ...corsHeaders(env) },
    });
  }
  return new Response(buf, {
    status: 200,
    headers: {
      "Content-Type": mime,
      "X-Content-Type-Options": "nosniff",
      "Content-Security-Policy": "default-src 'none'",
      "Cache-Control": "public, max-age=604800, s-maxage=604800",
      ...corsHeaders(env),
    },
  });
}

async function handleRedirect(jobId: string, env: Env): Promise<Response> {
  const siteUrl = (env.SITE_URL || "https://hirebase.example.com").replace(/\/+$/, "");
  const { rows } = await tursoQuery(
    env.TURSO_DATABASE_URL,
    env.TURSO_AUTH_TOKEN,
    "SELECT j.external_path, j.is_active, b.base_url, c.slug AS company_slug " +
      "FROM jobs j JOIN boards b ON b.id = j.board_id JOIN companies c ON c.id = j.company_id " +
      "WHERE j.id = ? LIMIT 1",
    [jobId]
  );
  if (!rows.length) {
    return Response.redirect(`${siteUrl}/jobs`, 302);
  }
  const r = rows[0];
  if (Number(r.is_active || 0) !== 1) {
    return Response.redirect(`${siteUrl}/companies/${encodeURIComponent(String(r.company_slug || ""))}`, 302);
  }
  return Response.redirect(deriveRedirectUrl(String(r.base_url || ""), String(r.external_path || "")), 302);
}

async function handleRss(env: Env): Promise<Response> {
  const siteUrl = (env.SITE_URL || "https://hirebase.example.com").replace(/\/+$/, "");
  const { rows } = await tursoQuery(
    env.TURSO_DATABASE_URL,
    env.TURSO_AUTH_TOKEN,
    "SELECT j.id, j.title, j.company_name, j.locations_text, j.external_path, j.sort_at, b.base_url " +
      "FROM jobs j JOIN boards b ON b.id = j.board_id WHERE j.is_active = 1 " +
      "ORDER BY j.sort_at DESC, j.id DESC LIMIT 50"
  );
  const items = rows
    .map((r) => {
      const link = deriveRedirectUrl(String(r.base_url || ""), String(r.external_path || ""));
      const title = `${r.title} — ${r.company_name}`;
      const loc = r.locations_text ? ` (${r.locations_text})` : "";
      return [
        "<item>",
        `<guid isPermaLink="false">${escapeXml(String(r.id))}</guid>`,
        `<title>${escapeXml(title + loc)}</title>`,
        `<link>${escapeXml(link)}</link>`,
        `<pubDate>${new Date(String(r.sort_at)).toUTCString()}</pubDate>`,
        "</item>",
      ].join("");
    })
    .join("");
  const xml = `<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Hirebase — Latest Global Jobs</title><link>${escapeXml(siteUrl)}</link><description>Newest direct employer career postings</description>${items}</channel></rss>`;
  return new Response(xml, {
    status: 200,
    headers: {
      "Content-Type": "application/rss+xml; charset=utf-8",
      "Cache-Control": "public, max-age=180, s-maxage=180",
      ...corsHeaders(env),
    },
  });
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: corsHeaders(env) });
    }
    if (request.method !== "GET") {
      return jsonResponse({ error: "Method not allowed" }, env, 405, 0);
    }

    const url = new URL(request.url);
    const path = url.pathname;

    if (path === "/api/health") {
      return jsonResponse({ ok: true, service: "hirebase-edge-api" }, env, 200, 30);
    }

    // Use Cloudflare Cache API for read endpoints (except redirects)
    const cacheable = !path.startsWith("/go/");
    const cache = typeof caches !== "undefined" ? (caches as unknown as { default: Cache }).default : null;
    if (cacheable && cache) {
      const hit = await cache.match(request);
      if (hit) return hit;
    }

    try {
      let resp: Response;
      if (path === "/api/jobs") {
        resp = await handleJobs(url, env);
      } else if (path === "/api/companies") {
        resp = await handleCompanies(url, env);
      } else if (path.startsWith("/api/companies/")) {
        resp = await handleCompanyDetail(decodeURIComponent(path.slice("/api/companies/".length)), env);
      } else if (path === "/api/stats") {
        resp = await handleStats(env);
      } else if (path.startsWith("/api/logo/")) {
        resp = await handleCompanyLogo(decodeURIComponent(path.slice("/api/logo/".length)), env);
      } else if (path === "/api/feed.xml") {
        resp = await handleRss(env);
      } else if (path.startsWith("/go/")) {
        resp = await handleRedirect(decodeURIComponent(path.slice("/go/".length)), env);
      } else {
        resp = jsonResponse({ error: "Not found" }, env, 404, 0);
      }

      if (cacheable && cache && (resp.status === 200 || (path.startsWith("/api/logo/") && resp.status === 404))) {
        ctx.waitUntil(cache.put(request, resp.clone()));
      }
      return resp;
    } catch (err) {
      const message = err instanceof Error ? err.message : "Internal error";
      return jsonResponse({ error: message }, env, 500, 0);
    }
  },
};
