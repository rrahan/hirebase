"use client";

import { useState } from "react";

// Company logo component using only verified logoUrl from API, with monogram fallback
export default function CompanyLogo({ name, logoUrl, size = "medium" }) {
    const [hasError, setHasError] = useState(false);

    const sizeClasses = {
        small: "h-10 w-10 p-1",
        medium: "h-12 w-12 p-1.5",
        large: "h-16 w-16 p-2",
    };

    const textSizes = {
        small: "text-sm",
        medium: "text-base",
        large: "text-xl",
    };

    const initial = name?.trim()?.charAt(0)?.toUpperCase() || "?";

    const showImage = !hasError && Boolean(logoUrl);

    return (
        <div
            className={`flex ${sizeClasses[size] || sizeClasses.medium} shrink-0 items-center justify-center rounded-xl ${showImage ? "bg-white" : "bg-secondary"} border border-border overflow-hidden`}
        >
            {showImage ? (
                <img
                    src={logoUrl}
                    alt={`${name} logo`}
                    loading="lazy"
                    className="h-full w-full object-contain pointer-events-none select-none"
                    draggable="false"
                    onContextMenu={(e) => e.preventDefault()}
                    onError={() => setHasError(true)}
                />
            ) : (
                <span className={`${textSizes[size] || textSizes.medium} font-semibold font-outfit text-foreground flex items-center justify-center h-full w-full`}>
                    {initial}
                </span>
            )}
        </div>
    );
}
