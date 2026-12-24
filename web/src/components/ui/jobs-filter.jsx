"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { SlidersHorizontal } from "lucide-react";
import { cn } from "@/lib/utils";

export const DEFAULT_FILTER_OPTIONS = {
    countries: [
        { value: "US", label: "United States (US)" },
        { value: "IN", label: "India (IN)" },
        { value: "GB", label: "United Kingdom (GB)" },
        { value: "CA", label: "Canada (CA)" },
        { value: "DE", label: "Germany (DE)" },
        { value: "AU", label: "Australia (AU)" },
        { value: "SG", label: "Singapore (SG)" },
        { value: "NL", label: "Netherlands (NL)" },
        { value: "IE", label: "Ireland (IE)" },
        { value: "FR", label: "France (FR)" },
        { value: "CH", label: "Switzerland (CH)" },
        { value: "SE", label: "Sweden (SE)" },
        { value: "PL", label: "Poland (PL)" },
        { value: "ES", label: "Spain (ES)" },
        { value: "JP", label: "Japan (JP)" },
        { value: "BR", label: "Brazil (BR)" },
    ],
    remoteModes: [
        { value: "remote", label: "Remote" },
        { value: "hybrid", label: "Hybrid" },
        { value: "onsite", label: "On-site" },
    ],
    tags: [
        { value: "software", label: "Software" },
        { value: "data", label: "Data / AI" },
        { value: "product", label: "Product" },
        { value: "design", label: "Design" },
        { value: "security", label: "Security" },
        { value: "finance", label: "Finance" },
        { value: "sales", label: "Sales" },
        { value: "operations", label: "Operations" },
        { value: "healthcare", label: "Healthcare" },
        { value: "hr", label: "HR / Recruiting" },
        { value: "intern", label: "Internship" },
        { value: "new_grad", label: "New Grad" },
        { value: "senior", label: "Senior / Lead" },
        { value: "manager", label: "Manager / Dir" },
    ],
    timeTypes: [
        { value: "full", label: "Full time" },
        { value: "part", label: "Part time" },
        { value: "contract", label: "Contract" },
        { value: "intern", label: "Intern" },
    ],
    sinceOptions: [
        { value: "1h", label: "Last 1 hour" },
        { value: "24h", label: "Last 24 hours" },
        { value: "7d", label: "Last 7 days" },
        { value: "30d", label: "Last 30 days" },
    ],
    atsSources: [{ value: "workday", label: "Workday" }],
};

const FilterColumn = ({ title, items, selectedValue, onSelect }) => (
    <div className="flex flex-col gap-2 min-w-0">
        <h3 className="text-xs font-semibold uppercase text-muted-foreground tracking-wider px-3 pb-1 font-outfit">
            {title}
        </h3>
        <div className="flex flex-col gap-0.5 max-h-[210px] overflow-y-auto scrollbar-hide">
            {items.map((item) => {
                const isSelected = selectedValue === item.value;
                return (
                    <button
                        key={item.value}
                        type="button"
                        onClick={() => onSelect(isSelected ? "" : item.value)}
                        className={cn(
                            "flex items-center px-3 py-1.5 rounded-md",
                            "transition-colors duration-100 text-left group cursor-pointer",
                            "hover:bg-secondary/50",
                            isSelected && "bg-secondary"
                        )}
                    >
                        <div className="flex items-center gap-2 flex-1 min-w-0">
                            <div
                                className={cn(
                                    "w-3.5 h-3.5 rounded-full border-2 flex items-center justify-center transition-all duration-150 shrink-0",
                                    isSelected
                                        ? "border-[#149F65]"
                                        : "border-muted-foreground/50 group-hover:border-muted-foreground"
                                )}
                            >
                                {isSelected && <div className="w-1.5 h-1.5 rounded-full bg-[#149F65]" />}
                            </div>
                            <span className="text-[13px] text-foreground truncate font-outfit">
                                {item.label}
                            </span>
                        </div>
                    </button>
                );
            })}
        </div>
    </div>
);

export function JobsFilterButton({ isOpen, onClick, totalSelected }) {
    return (
        <motion.button
            type="button"
            onClick={onClick}
            whileTap={{ scale: 0.98 }}
            className={cn(
                "flex items-center gap-1.5 px-3 py-2 rounded-lg text-sm font-medium font-outfit cursor-pointer",
                "bg-transparent text-muted-foreground hover:text-foreground",
                "transition-all duration-150",
                isOpen && "text-foreground"
            )}
        >
            <SlidersHorizontal size={18} className="shrink-0" />
            <span className="hidden sm:inline">Filters</span>
            {totalSelected > 0 && (
                <motion.span
                    initial={{ scale: 0 }}
                    animate={{ scale: 1 }}
                    className="px-1.5 py-0.5 rounded-full bg-[#149F65] text-white text-xs font-semibold min-w-[20px] text-center"
                >
                    {totalSelected}
                </motion.span>
            )}
        </motion.button>
    );
}

export function JobsFilterPanel({
    isOpen,
    selectedFilters,
    onFiltersChange,
    onClearAll,
}) {
    const update = (key, value) => {
        onFiltersChange({
            ...selectedFilters,
            [key]: value,
        });
    };

    const totalSelected = Object.values(selectedFilters).filter(Boolean).length;

    return (
        <AnimatePresence>
            {isOpen && (
                <motion.div
                    initial={{ opacity: 0, height: 0 }}
                    animate={{ opacity: 1, height: "auto" }}
                    exit={{ opacity: 0, height: 0 }}
                    transition={{ duration: 0.25, ease: [0.16, 1, 0.3, 1] }}
                    className="overflow-hidden"
                >
                    <div
                        className={cn(
                            "mt-3 p-4",
                            "bg-popover border border-border rounded-xl",
                            "shadow-[0_20px_25px_-5px_rgba(0,0,0,0.15),0_10px_10px_-5px_rgba(0,0,0,0.1)]"
                        )}
                    >
                        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-4">
                            <FilterColumn
                                title="Country"
                                items={DEFAULT_FILTER_OPTIONS.countries}
                                selectedValue={selectedFilters.country}
                                onSelect={(v) => update("country", v)}
                            />
                            <FilterColumn
                                title="Work Mode"
                                items={DEFAULT_FILTER_OPTIONS.remoteModes}
                                selectedValue={selectedFilters.remote}
                                onSelect={(v) => update("remote", v)}
                            />
                            <FilterColumn
                                title="Role Tag"
                                items={DEFAULT_FILTER_OPTIONS.tags}
                                selectedValue={selectedFilters.tag}
                                onSelect={(v) => update("tag", v)}
                            />
                            <FilterColumn
                                title="Posted"
                                items={DEFAULT_FILTER_OPTIONS.sinceOptions}
                                selectedValue={selectedFilters.since}
                                onSelect={(v) => update("since", v)}
                            />
                            <FilterColumn
                                title="Job Type"
                                items={DEFAULT_FILTER_OPTIONS.timeTypes}
                                selectedValue={selectedFilters.timeType}
                                onSelect={(v) => update("timeType", v)}
                            />
                            <FilterColumn
                                title="Source ATS"
                                items={DEFAULT_FILTER_OPTIONS.atsSources}
                                selectedValue={selectedFilters.ats}
                                onSelect={(v) => update("ats", v)}
                            />
                        </div>

                        {totalSelected > 0 && (
                            <div className="mt-4 pt-4 border-t border-border">
                                <button
                                    type="button"
                                    onClick={onClearAll}
                                    className={cn(
                                        "w-full px-3 py-2 rounded-lg text-sm font-medium font-outfit",
                                        "bg-secondary text-foreground hover:bg-secondary/80",
                                        "transition-colors duration-150 cursor-pointer"
                                    )}
                                >
                                    Clear All Filters
                                </button>
                            </div>
                        )}
                    </div>
                </motion.div>
            )}
        </AnimatePresence>
    );
}

export function useJobsFilter() {
    const [isOpen, setIsOpen] = useState(false);
    return {
        isOpen,
        toggleOpen: () => setIsOpen((prev) => !prev),
        close: () => setIsOpen(false),
    };
}

export const scrollbarHideStyles = `
    .scrollbar-hide::-webkit-scrollbar {
        display: none;
    }
    .scrollbar-hide {
        -ms-overflow-style: none;
        scrollbar-width: none;
        -webkit-overflow-scrolling: touch;
    }
`;

export default JobsFilterPanel;
