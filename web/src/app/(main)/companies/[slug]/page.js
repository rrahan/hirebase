import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, ExternalLink, Globe } from "lucide-react";
import CompanyLogo from "@/components/company-logo";
import JobListingComponent from "@/components/smoothui/job-listing-component";
import { BreadcrumbSchema } from "@/components/structured-data";
import { fetchCompanyDetail, fetchJobs, getCompanyLogoUrl, safeExternalUrl } from "@/lib/api";

export const dynamic = "force-dynamic";

const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL || "https://hirebase.xyz").replace(/\/+$/, "");

export async function generateMetadata({ params }) {
    const { slug } = await params;
    const detail = await fetchCompanyDetail(slug, { cache: "no-store" }).catch(() => null);
    if (!detail?.company) {
        return { title: "Company Not Found" };
    }
    return {
        title: `${detail.company.name} Jobs`,
        description: `View ${detail.company.open_job_count.toLocaleString()} open positions directly from ${detail.company.name}'s official career portals.`,
        alternates: {
            canonical: `${SITE_URL}/companies/${encodeURIComponent(slug)}`,
        },
    };
}

export default async function CompanyDetailPage({ params }) {
    const { slug } = await params;
    const detail = await fetchCompanyDetail(slug, { cache: "no-store" }).catch(() => null);
    if (!detail?.company) {
        notFound();
    }

    const { company, boards = [] } = detail;
    const resolvedLogoUrl = company.logo_url || getCompanyLogoUrl(company.slug);
    const jobsRes = await fetchJobs({ company: slug, limit: 30 }, { cache: "no-store" }).catch(() => ({
        jobs: [],
    }));
    const jobs = (jobsRes.jobs || []).map((job) => ({
        ...job,
        logo: <CompanyLogo name={company.name} logoUrl={resolvedLogoUrl} size="small" />,
    }));

    return (
        <div className="min-h-screen py-10">
            <BreadcrumbSchema
                items={[
                    { name: "Home", url: SITE_URL },
                    { name: "Companies", url: `${SITE_URL}/companies` },
                    { name: company.name, url: `${SITE_URL}/companies/${encodeURIComponent(slug)}` },
                ]}
            />

            <div className="mx-auto max-w-3xl px-6">
                <Link
                    href="/companies"
                    className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground font-outfit mb-6 transition-colors"
                >
                    <ArrowLeft className="h-4 w-4" />
                    All companies
                </Link>

                {/* Header */}
                <div className="flex items-start gap-4 pb-6 border-b border-border">
                    <CompanyLogo name={company.name} logoUrl={resolvedLogoUrl} size="large" />
                    <div className="min-w-0 flex-1">
                        <h1 className="text-2xl sm:text-3xl font-semibold font-outfit text-foreground">
                            {company.name}
                        </h1>
                        <div className="mt-1 flex flex-wrap items-center gap-3 text-sm text-muted-foreground font-geist">
                            <span>
                                {Number(company.open_job_count || 0).toLocaleString()} open role
                                {company.open_job_count === 1 ? "" : "s"}
                            </span>
                            <span>·</span>
                            <span>
                                {boards.length} active board{boards.length === 1 ? "" : "s"}
                            </span>
                            {company.domain && (
                                <a
                                    href={safeExternalUrl(`https://${company.domain}`)}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="inline-flex items-center gap-1 hover:text-foreground transition-colors"
                                >
                                    <Globe className="h-3.5 w-3.5" />
                                    {company.domain}
                                </a>
                            )}
                        </div>
                    </div>
                </div>

                {/* Source boards */}
                {boards.length > 0 && (
                    <div className="py-6 border-b border-border">
                        <h2 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground font-outfit mb-3">
                            Tracked Career Boards
                        </h2>
                        <div className="flex flex-wrap gap-2">
                            {boards.map((board) => (
                                <a
                                    key={board.id}
                                    href={safeExternalUrl(board.base_url)}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-geist text-foreground hover:bg-secondary/60 transition-colors"
                                >
                                    <span className="uppercase text-[10px] text-[#149F65] font-semibold">
                                        {board.ats_type}
                                    </span>
                                    <span>{board.site_id}</span>
                                    <span className="text-muted-foreground">
                                        ({Number(board.last_job_count || 0).toLocaleString()})
                                    </span>
                                    <ExternalLink className="h-3 w-3 text-muted-foreground" />
                                </a>
                            ))}
                        </div>
                    </div>
                )}

                {/* Open jobs */}
                <div className="pt-6">
                    <div className="flex items-center justify-between mb-4">
                        <h2 className="text-lg font-semibold font-outfit text-foreground">
                            Latest Openings
                        </h2>
                        <Link
                            href={`/jobs?company=${encodeURIComponent(slug)}`}
                            className="text-sm font-outfit text-[#149F65] hover:underline"
                        >
                            Filter in job search
                        </Link>
                    </div>

                    {jobs.length > 0 ? (
                        <div className="border border-border rounded-xl bg-card overflow-hidden">
                            <JobListingComponent jobs={jobs} className="p-0!" />
                        </div>
                    ) : (
                        <div className="py-12 text-center border border-border rounded-xl bg-card font-outfit text-muted-foreground text-sm">
                            No active openings indexed right now.
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}
