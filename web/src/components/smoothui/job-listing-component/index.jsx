"use client";

import { ExternalLink, MapPin } from "lucide-react";
import { formatRelativeTime, safeExternalUrl } from "@/lib/api";

function remoteLabel(remoteType) {
    if (remoteType === "remote") return "Remote";
    if (remoteType === "hybrid") return "Hybrid";
    if (remoteType === "onsite") return "On-site";
    return null;
}

export default function JobListingComponent({ jobs, className, onJobClick }) {
    return (
        <div className={`relative flex items-start ${className || ""}`}>
            <div className="relative flex w-full flex-col divide-y divide-border">
                {jobs.map((job, index) => {
                    const href = safeExternalUrl(job.redirect_url);
                    const locationParts = [];
                    if (job.locations_text) {
                        locationParts.push(job.locations_text);
                    }
                    const extraLocCount = Array.isArray(job.additional_locs) ? job.additional_locs.length : 0;
                    const mode = remoteLabel(job.remote_type);
                    const timestamp = job.posted_label || formatRelativeTime(job.sort_at);
                    const visibleTags = Array.isArray(job.tags) ? job.tags.slice(0, 3) : [];

                    return (
                        <a
                            key={job.id || `${job.company_slug}-${index}`}
                            href={href}
                            target="_blank"
                            rel="noopener noreferrer"
                            onClick={() => onJobClick?.(job)}
                            className="group flex w-full flex-row items-start sm:items-center gap-4 bg-background p-4 hover:bg-secondary/50 transition-colors font-geist"
                        >
                            {/* Logo / monogram */}
                            <div className="shrink-0 pt-0.5 sm:pt-0">{job.logo}</div>

                            {/* Job metadata */}
                            <div className="flex min-w-0 flex-1 flex-col gap-1">
                                <div className="flex items-start justify-between gap-2">
                                    <div className="font-medium text-foreground text-sm sm:text-[15px] leading-snug group-hover:text-[#149F65] transition-colors truncate">
                                        {job.title}
                                    </div>
                                    <ExternalLink
                                        className="h-3.5 w-3.5 shrink-0 text-muted-foreground opacity-60 group-hover:opacity-100 group-hover:text-[#149F65] transition-all mt-0.5"
                                        aria-hidden="true"
                                    />
                                </div>

                                <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-muted-foreground text-xs">
                                    <span className="text-foreground/85 font-medium">{job.company_name}</span>
                                    {locationParts.length > 0 && (
                                        <>
                                            <span>·</span>
                                            <span className="inline-flex items-center gap-1">
                                                <MapPin className="h-3 w-3 shrink-0" />
                                                {locationParts[0]}
                                                {extraLocCount > 0 && (
                                                    <span className="text-muted-foreground/80">+{extraLocCount}</span>
                                                )}
                                            </span>
                                        </>
                                    )}
                                    {job.country_code && (
                                        <>
                                            <span>·</span>
                                            <span>{job.country_code}</span>
                                        </>
                                    )}
                                    {timestamp && (
                                        <>
                                            <span>·</span>
                                            <span>{timestamp}</span>
                                        </>
                                    )}
                                </div>

                                {/* Lightweight chips */}
                                <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                                    {mode && (
                                        <span className="rounded bg-[#149F65]/15 px-1.5 py-0.5 text-[11px] font-medium text-[#149F65]">
                                            {mode}
                                        </span>
                                    )}
                                    {job.time_type && (
                                        <span className="rounded bg-secondary px-1.5 py-0.5 text-[11px] text-muted-foreground">
                                            {job.time_type}
                                        </span>
                                    )}
                                    {visibleTags.map((tag) => (
                                        <span
                                            key={tag}
                                            className="rounded bg-secondary px-1.5 py-0.5 text-[11px] text-muted-foreground"
                                        >
                                            {tag.replace("_", " ")}
                                        </span>
                                    ))}
                                    {job.external_req_id && (
                                        <span className="rounded bg-secondary/60 px-1.5 py-0.5 text-[11px] font-mono text-muted-foreground/80">
                                            {job.external_req_id}
                                        </span>
                                    )}
                                    {job.also_listed_count > 0 && (
                                        <span className="rounded bg-secondary/60 px-1.5 py-0.5 text-[11px] text-muted-foreground">
                                            +{job.also_listed_count} board{job.also_listed_count > 1 ? "s" : ""}
                                        </span>
                                    )}
                                    <span className="ml-auto rounded border border-border px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-muted-foreground/80">
                                        {job.ats_type || "workday"}
                                    </span>
                                </div>
                            </div>
                        </a>
                    );
                })}
            </div>
        </div>
    );
}
