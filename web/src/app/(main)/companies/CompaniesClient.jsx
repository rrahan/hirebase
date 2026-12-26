"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ArrowRight, Search } from "lucide-react";
import { Input } from "@/components/ui/input";
import CompanyLogo from "@/components/company-logo";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchCompanies, getCompanyLogoUrl } from "@/lib/api";

export default function CompaniesClient({ initialCompanies, initialConfigured, initialError }) {
    const [query, setQuery] = useState("");
    const [companies, setCompanies] = useState(initialCompanies || []);
    const [configured, setConfigured] = useState(Boolean(initialConfigured));
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState(initialError || null);
    const isInitialMount = useRef(true);

    useEffect(() => {
        if (isInitialMount.current) {
            isInitialMount.current = false;
            return;
        }
        const timer = setTimeout(async () => {
            try {
                setLoading(true);
                setError(null);
                const result = await fetchCompanies({ q: query, limit: 60 });
                setConfigured(result.configured);
                setCompanies(result.companies);
            } catch (err) {
                setError(err.message);
            } finally {
                setLoading(false);
            }
        }, 250);
        return () => clearTimeout(timer);
    }, [query]);

    return (
        <div className="min-h-screen py-14">
            <div className="mx-auto max-w-4xl px-6">
                <div className="text-center mb-10">
                    <h1 className="text-3xl sm:text-4xl md:text-5xl font-semibold font-outfit text-foreground">
                        Companies hiring directly
                    </h1>
                    <p className="mt-3 text-muted-foreground font-outfit text-base md:text-lg max-w-xl mx-auto">
                        Explore employers sorted by live open requisitions across verified career boards.
                    </p>
                </div>

                <div className="relative mb-8">
                    <Search className="absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-muted-foreground" />
                    <Input
                        type="text"
                        placeholder="Search companies..."
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        className="h-12 pl-12 bg-background border-border rounded-xl font-outfit"
                    />
                </div>

                {!configured ? (
                    <div className="py-12 px-6 text-center border border-border rounded-xl bg-card font-outfit">
                        <h2 className="text-lg font-semibold text-foreground">API endpoint not configured</h2>
                        <p className="mt-2 text-sm text-muted-foreground">
                            Set <code className="font-mono text-foreground">NEXT_PUBLIC_API_URL</code> to load live company profiles.
                        </p>
                    </div>
                ) : error ? (
                    <div className="py-12 text-center border border-border rounded-xl bg-card font-outfit">
                        <p className="text-destructive font-medium">{error}</p>
                    </div>
                ) : loading ? (
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        {[...Array(8)].map((_, i) => (
                            <Skeleton key={i} className="h-20 rounded-xl" />
                        ))}
                    </div>
                ) : companies.length === 0 ? (
                    <div className="py-16 text-center border border-border rounded-xl font-outfit">
                        <p className="text-muted-foreground">No matching companies found.</p>
                    </div>
                ) : (
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        {companies.map((company) => (
                            <Link
                                key={company.id}
                                href={`/companies/${encodeURIComponent(company.slug)}`}
                                className="group flex items-center gap-3.5 rounded-xl border border-border bg-card p-4 hover:bg-secondary/50 transition-colors"
                            >
                                <CompanyLogo
                                    name={company.name}
                                    logoUrl={company.logo_url || getCompanyLogoUrl(company.slug)}
                                    size="small"
                                />
                                <div className="min-w-0 flex-1">
                                    <div className="font-medium font-outfit text-foreground group-hover:text-[#149F65] transition-colors truncate">
                                        {company.name}
                                    </div>
                                    <div className="text-xs text-muted-foreground font-geist">
                                        {company.open_job_count.toLocaleString()} open role
                                        {company.open_job_count === 1 ? "" : "s"}
                                    </div>
                                </div>
                                <ArrowRight className="h-4 w-4 shrink-0 text-muted-foreground group-hover:text-[#149F65] transition-colors" />
                            </Link>
                        ))}
                    </div>
                )}
            </div>
        </div>
    );
}
