"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import Link from "next/link";
import { Rss, Search, X } from "lucide-react";
import { Input } from "@/components/ui/input";
import JobListingComponent from "@/components/smoothui/job-listing-component";
import CompanyLogo from "@/components/company-logo";
import { Badge2 } from "@/components/ui/badge2";
import { ChevronDownIcon } from "@/components/ui/chevron-down";
import { Spinner } from "@/components/kibo-ui/spinner";
import { Skeleton } from "@/components/ui/skeleton";
import {
    JobsFilterButton,
    JobsFilterPanel,
    useJobsFilter,
    scrollbarHideStyles,
} from "@/components/ui/jobs-filter";
import { fetchJobs, getCompanyLogoUrl, getRssFeedUrl } from "@/lib/api";

function hydrateJob(job) {
    return {
        ...job,
        logo: (
            <CompanyLogo
                name={job.company_name || job.company_slug}
                logoUrl={job.logo_url || getCompanyLogoUrl(job.company_slug)}
                size="small"
            />
        ),
    };
}

export default function JobsPageClient({
    initialJobs,
    initialNextCursor,
    initialHasMore,
    initialBroadWindow,
    initialConfigured,
    initialError,
    initialStats,
    initialQuery,
}) {
    const [searchQuery, setSearchQuery] = useState(initialQuery?.q || "");
    const [companyFilter, setCompanyFilter] = useState(initialQuery?.company || "");
    const [filters, setFilters] = useState({
        country: initialQuery?.country || "",
        remote: initialQuery?.remote || "",
        tag: initialQuery?.tag || "",
        since: initialQuery?.since || "",
        timeType: initialQuery?.timeType || "",
        ats: initialQuery?.ats || "",
    });
    const [jobs, setJobs] = useState(() => (initialJobs || []).map(hydrateJob));
    const [nextCursor, setNextCursor] = useState(initialNextCursor || null);
    const [hasMore, setHasMore] = useState(Boolean(initialHasMore));
    const [broadWindowApplied, setBroadWindowApplied] = useState(Boolean(initialBroadWindow));
    const [configured, setConfigured] = useState(Boolean(initialConfigured));
    const [loading, setLoading] = useState(false);
    const [loadingMore, setLoadingMore] = useState(false);
    const [error, setError] = useState(initialError || null);

    const { isOpen: isFilterOpen, toggleOpen: toggleFilter } = useJobsFilter();
    const isInitialMount = useRef(true);
    const rssUrl = getRssFeedUrl();

    const totalSelectedFilters = Object.values(filters).filter(Boolean).length;

    const clearAllFilters = () => {
        setFilters({
            country: "",
            remote: "",
            tag: "",
            since: "",
            timeType: "",
            ats: "",
        });
        setCompanyFilter("");
    };

    const loadJobs = useCallback(
        async ({ cursor = null, append = false } = {}) => {
            try {
                if (append) {
                    setLoadingMore(true);
                } else {
                    setLoading(true);
                }
                setError(null);

                const result = await fetchJobs({
                    q: searchQuery,
                    company: companyFilter,
                    country: filters.country,
                    remote: filters.remote,
                    tag: filters.tag,
                    since: filters.since,
                    timeType: filters.timeType,
                    ats: filters.ats,
                    cursor,
                    limit: 20,
                });

                setConfigured(result.configured);
                const hydrated = result.jobs.map(hydrateJob);
                setJobs((prev) => (append ? [...prev, ...hydrated] : hydrated));
                setNextCursor(result.nextCursor);
                setHasMore(result.hasMore);
                setBroadWindowApplied(Boolean(result.meta?.broadSearchWindowApplied));
            } catch (err) {
                console.error("Error fetching jobs:", err);
                setError(err.message);
            } finally {
                setLoading(false);
                setLoadingMore(false);
            }
        },
        [searchQuery, companyFilter, filters]
    );

    useEffect(() => {
        if (isInitialMount.current) {
            isInitialMount.current = false;
            return;
        }
        const timer = setTimeout(() => {
            loadJobs({ cursor: null, append: false });
        }, 250);
        return () => clearTimeout(timer);
    }, [searchQuery, companyFilter, filters, loadJobs]);

    const handleLoadMore = () => {
        if (hasMore && nextCursor && !loadingMore) {
            loadJobs({ cursor: nextCursor, append: true });
        }
    };

    const openJobsCount = Number(initialStats?.total_open_jobs || 0);
    const activeBoardsCount = Number(initialStats?.total_active_boards || 0);

    const JobListingSkeleton = () => (
        <div className="border border-border rounded-xl bg-card overflow-hidden">
            {[...Array(8)].map((_, i) => (
                <div key={i} className="flex items-center gap-4 p-4 border-b border-border last:border-b-0">
                    <Skeleton className="h-10 w-10 rounded-lg shrink-0" />
                    <div className="flex-1 space-y-2">
                        <Skeleton className="h-4 w-3/4" />
                        <Skeleton className="h-3 w-1/2" />
                    </div>
                </div>
            ))}
        </div>
    );

    return (
        <div className="min-h-screen">
            {/* Hero Header */}
            <section className="pt-14 pb-8">
                <div className="mx-auto max-w-3xl px-6 text-center">
                    <div className="font-geist selection:bg-[#149F65] selection:text-white flex justify-center mb-6">
                        <Badge2 variant="animated-border">
                            {openJobsCount > 0
                                ? `${openJobsCount.toLocaleString()} open roles · ${activeBoardsCount.toLocaleString()} live boards`
                                : "Direct index · Official career portals"}
                        </Badge2>
                    </div>

                    <h1 className="selection:bg-[#149F65] selection:text-white text-2xl sm:text-3xl md:text-4xl lg:text-5xl font-semibold font-outfit text-foreground">
                        Fresh jobs straight from the source.
                    </h1>

                    <p className="selection:bg-[#149F65] selection:text-white mt-4 font-outfit text-base text-muted-foreground md:text-lg max-w-xl mx-auto">
                        Lightweight metadata search across public employer career boards.
                        <br className="hidden sm:block" />
                        Click any role to open the official application page.
                    </p>
                </div>
            </section>

            {/* Search & Filters */}
            <section className="pb-4">
                <div className="mx-auto max-w-3xl px-6">
                    <div className="relative">
                        <Search className="absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-muted-foreground" />
                        <Input
                            type="text"
                            placeholder="Search title, company, location, or tag..."
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            className="h-14 pl-12 pr-28 bg-background border-border rounded-xl text-base font-outfit shadow-sm focus:ring-2 focus:ring-[#149F65]/20 focus:border-[#149F65] transition-all"
                        />
                        <div className="absolute right-2 top-1/2 -translate-y-1/2">
                            <JobsFilterButton
                                isOpen={isFilterOpen}
                                onClick={toggleFilter}
                                totalSelected={totalSelectedFilters}
                            />
                        </div>
                    </div>

                    {/* Active quick chips */}
                    <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-xs font-outfit text-muted-foreground">
                        <div className="flex flex-wrap items-center gap-2">
                            {companyFilter && (
                                <button
                                    type="button"
                                    onClick={() => setCompanyFilter("")}
                                    className="inline-flex items-center gap-1 rounded-full bg-secondary px-2.5 py-1 text-foreground hover:bg-secondary/80 cursor-pointer"
                                >
                                    Company: {companyFilter}
                                    <X className="h-3 w-3" />
                                </button>
                            )}
                            {broadWindowApplied && (
                                <span className="text-muted-foreground/90">
                                    Broad single-word search limited to the last 30 days — add a country, company, or time filter to refine.
                                </span>
                            )}
                        </div>
                        <div className="flex items-center gap-3 ml-auto">
                            <Link href="/companies" className="hover:text-foreground transition-colors">
                                Companies
                            </Link>
                            <a
                                href={rssUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex items-center gap-1 hover:text-foreground transition-colors"
                            >
                                <Rss className="h-3.5 w-3.5" />
                                RSS
                            </a>
                        </div>
                    </div>

                    <JobsFilterPanel
                        isOpen={isFilterOpen}
                        selectedFilters={filters}
                        onFiltersChange={setFilters}
                        onClearAll={clearAllFilters}
                    />
                    <style jsx global>{scrollbarHideStyles}</style>
                </div>
            </section>

            {/* Job Listings */}
            <section className="py-4 pb-12">
                <div className="mx-auto max-w-3xl px-6">
                    {!configured ? (
                        <div className="py-12 px-6 text-center border border-border rounded-xl bg-card font-outfit">
                            <h3 className="text-lg font-semibold text-foreground">API endpoint not configured</h3>
                            <p className="mt-2 text-sm text-muted-foreground">
                                Set <code className="font-mono text-foreground">NEXT_PUBLIC_API_URL</code> to your
                                Cloudflare Workers edge API URL to load live job listings.
                            </p>
                        </div>
                    ) : error ? (
                        <div className="py-12 px-6 text-center border border-border rounded-xl bg-card font-outfit">
                            <h3 className="text-lg font-semibold text-destructive">Error loading jobs</h3>
                            <p className="mt-2 text-sm text-muted-foreground">{error}</p>
                            <button
                                type="button"
                                onClick={() => loadJobs({ cursor: null, append: false })}
                                className="mt-4 px-4 py-2 bg-[#149F65] text-white rounded-lg hover:bg-[#107A4D] transition-colors cursor-pointer"
                            >
                                Try Again
                            </button>
                        </div>
                    ) : loading ? (
                        <JobListingSkeleton />
                    ) : jobs.length > 0 ? (
                        <div className="selection:bg-[#149F65] selection:text-white border border-border rounded-xl bg-card overflow-hidden">
                            <JobListingComponent jobs={jobs} className="p-0!" />
                            {hasMore && nextCursor && (
                                <div className="border-t border-border">
                                    <button
                                        type="button"
                                        onClick={handleLoadMore}
                                        disabled={loadingMore}
                                        className="flex items-center justify-center gap-2 w-full py-2.5 text-sm font-medium text-muted-foreground hover:text-foreground hover:bg-secondary/50 transition-colors font-outfit disabled:opacity-50 cursor-pointer"
                                    >
                                        {loadingMore ? (
                                            <>
                                                <Spinner size={15} />
                                                Loading...
                                            </>
                                        ) : (
                                            <>
                                                Load More
                                                <ChevronDownIcon />
                                            </>
                                        )}
                                    </button>
                                </div>
                            )}
                        </div>
                    ) : (
                        <div className="selection:bg-[#149F65] selection:text-white py-16 text-center border border-border rounded-xl">
                            <div className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-secondary">
                                <Search className="h-8 w-8 text-muted-foreground" />
                            </div>
                            <h3 className="text-lg font-semibold font-outfit">No jobs found</h3>
                            <p className="mt-2 text-muted-foreground font-outfit text-sm">
                                Try broadening your search or clearing active filters.
                            </p>
                        </div>
                    )}
                </div>
            </section>
        </div>
    );
}
