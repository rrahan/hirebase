/**
 * Client helpers for the Hirebase Cloudflare Workers edge API.
 */

export function getApiBaseUrl() {
    return (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/+$/, "");
}

export function getSiteUrl() {
    return (process.env.NEXT_PUBLIC_SITE_URL || "https://hirebase.xyz").replace(/\/+$/, "");
}

export function getRssFeedUrl() {
    const base = getApiBaseUrl();
    return base ? `${base}/api/feed.xml` : "/api/feed.xml";
}

export function getCompanyLogoUrl(slug) {
    const base = getApiBaseUrl();
    if (!base || !slug) return null;
    return `${base}/api/logo/${encodeURIComponent(String(slug).trim().toLowerCase())}?v=3`;
}

export function buildJobsQueryString(params = {}) {
    const qs = new URLSearchParams();
    const keys = ["q", "country", "remote", "timeType", "company", "ats", "tag", "since", "cursor", "limit"];
    for (const key of keys) {
        const value = params[key];
        if (value !== undefined && value !== null && String(value).trim() !== "") {
            qs.set(key, String(value).trim());
        }
    }
    return qs.toString();
}

export async function fetchJobs(params = {}, fetchOptions = {}) {
    const base = getApiBaseUrl();
    if (!base) {
        return {
            jobs: [],
            nextCursor: null,
            hasMore: false,
            meta: { rowsRead: 0, broadSearchWindowApplied: false },
            configured: false,
        };
    }

    const query = buildJobsQueryString(params);
    const url = `${base}/api/jobs${query ? `?${query}` : ""}`;
    const res = await fetch(url, fetchOptions);
    if (!res.ok) {
        throw new Error(`Failed to fetch jobs (${res.status})`);
    }
    const data = await res.json();
    return {
        jobs: Array.isArray(data.jobs) ? data.jobs : [],
        nextCursor: data.nextCursor || null,
        hasMore: Boolean(data.hasMore),
        meta: data.meta || { rowsRead: 0, broadSearchWindowApplied: false },
        configured: true,
    };
}

export async function fetchCompanies({ q = "", limit = 40 } = {}, fetchOptions = {}) {
    const base = getApiBaseUrl();
    if (!base) {
        return { companies: [], configured: false };
    }
    const qs = new URLSearchParams();
    if (q.trim()) qs.set("q", q.trim());
    qs.set("limit", String(limit));
    const res = await fetch(`${base}/api/companies?${qs.toString()}`, fetchOptions);
    if (!res.ok) {
        throw new Error(`Failed to fetch companies (${res.status})`);
    }
    const data = await res.json();
    return {
        companies: Array.isArray(data.companies) ? data.companies : [],
        configured: true,
    };
}

export async function fetchCompanyDetail(slug, fetchOptions = {}) {
    const base = getApiBaseUrl();
    if (!base || !slug) return null;
    const res = await fetch(`${base}/api/companies/${encodeURIComponent(slug)}`, fetchOptions);
    if (res.status === 404) return null;
    if (!res.ok) {
        throw new Error(`Failed to fetch company (${res.status})`);
    }
    return res.json();
}

export async function fetchStats(fetchOptions = {}) {
    const base = getApiBaseUrl();
    if (!base) {
        return {
            stats: { total_open_jobs: 0, total_active_boards: 0, total_companies: 0 },
            updatedAt: null,
        };
    }
    const res = await fetch(`${base}/api/stats`, fetchOptions);
    if (!res.ok) {
        return {
            stats: { total_open_jobs: 0, total_active_boards: 0, total_companies: 0 },
            updatedAt: null,
        };
    }
    const data = await res.json();
    return {
        stats: {
            total_open_jobs: Number(data?.stats?.total_open_jobs || 0),
            total_active_boards: Number(data?.stats?.total_active_boards || 0),
            total_companies: Number(data?.stats?.total_companies || 0),
        },
        updatedAt: data?.updatedAt || null,
    };
}

export function formatRelativeTime(isoString) {
    if (!isoString) return "";
    const ts = Date.parse(isoString);
    if (Number.isNaN(ts)) return "";
    const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diffSec < 60) return "just now";
    const diffMin = Math.floor(diffSec / 60);
    if (diffMin < 60) return `${diffMin}m ago`;
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return `${diffHr}h ago`;
    const diffDay = Math.floor(diffHr / 24);
    if (diffDay < 30) return `${diffDay}d ago`;
    const diffMo = Math.floor(diffDay / 30);
    return `${diffMo}mo ago`;
}

export function safeExternalUrl(url) {
    if (!url || typeof url !== "string") return "#";
    try {
        const parsed = new URL(url);
        if (parsed.protocol === "https:" || parsed.protocol === "http:") {
            return parsed.toString();
        }
    } catch {
        return "#";
    }
    return "#";
}
