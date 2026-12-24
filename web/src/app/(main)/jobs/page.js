import JobsPageClient from "./JobsPageClient";
import { fetchJobs, fetchStats } from "@/lib/api";

export const dynamic = "force-dynamic";

function firstString(value) {
    if (Array.isArray(value)) return value[0] || "";
    return typeof value === "string" ? value : "";
}

export default async function JobsPage({ searchParams }) {
    const resolved = (await searchParams) || {};
    const initialQuery = {
        q: firstString(resolved.q),
        country: firstString(resolved.country).toUpperCase(),
        remote: firstString(resolved.remote).toLowerCase(),
        timeType: firstString(resolved.timeType),
        company: firstString(resolved.company).toLowerCase(),
        tag: firstString(resolved.tag).toLowerCase(),
        since: firstString(resolved.since).toLowerCase(),
        ats: firstString(resolved.ats).toLowerCase(),
    };

    const [jobsResult, statsResult] = await Promise.all([
        fetchJobs({ ...initialQuery, limit: 20 }, { cache: "no-store" }).catch((err) => {
            console.error("Error fetching jobs for SSR:", err);
            return {
                jobs: [],
                nextCursor: null,
                hasMore: false,
                meta: { rowsRead: 0, broadSearchWindowApplied: false },
                configured: true,
                error: err.message,
            };
        }),
        fetchStats({ cache: "no-store" }).catch(() => ({
            stats: { total_open_jobs: 0, total_active_boards: 0, total_companies: 0 },
            updatedAt: null,
        })),
    ]);

    return (
        <JobsPageClient
            initialJobs={jobsResult.jobs}
            initialNextCursor={jobsResult.nextCursor}
            initialHasMore={jobsResult.hasMore}
            initialBroadWindow={Boolean(jobsResult.meta?.broadSearchWindowApplied)}
            initialConfigured={jobsResult.configured !== false}
            initialError={jobsResult.error || null}
            initialStats={statsResult.stats}
            initialQuery={initialQuery}
        />
    );
}
