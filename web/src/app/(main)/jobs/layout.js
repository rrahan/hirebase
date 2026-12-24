import UnderlineToBackground from "@/components/fancy/text/underline-to-background";

const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL || "https://hirebase.xyz").replace(/\/+$/, "");

export const metadata = {
    title: "Browse Jobs",
    description:
        "Search fresh openings directly from thousands of official employer career portals worldwide. Filter by country, remote mode, role tag, job type, and recency.",
    keywords: [
        "global jobs",
        "workday jobs",
        "direct career portal jobs",
        "remote jobs",
        "software engineer jobs",
        "fresh job listings",
    ],
    alternates: {
        canonical: `${SITE_URL}/jobs`,
    },
    openGraph: {
        title: "Browse Jobs | hirebase",
        description: "Live openings from official employer career portals. Click any role to apply directly.",
        images: [
            {
                url: "/og-image.png",
                width: 1200,
                height: 630,
                alt: "hirebase - Browse Jobs",
            },
        ],
    },
    twitter: {
        card: "summary_large_image",
        title: "Browse Jobs | hirebase",
        description: "Live job index across thousands of official employer career portals.",
        images: ["/og-image.png"],
    },
};

const SimpleFooter = () => (
    <footer className="border-t border-border bg-background font-outfit py-1">
        <div className="mx-auto max-w-6xl px-6">
            <div className="flex items-center justify-center gap-2 py-2 text-xs md:text-sm text-foreground/70">
                <span className="text-foreground">
                    Built with ❤️ by{" "}
                    <a href="https://rahan.eu?utm_source=hirebase.xyz" target="_blank" rel="noopener">
                        <UnderlineToBackground underlineHeightRatio={0} className="cursor-pointer">
                            rahan
                        </UnderlineToBackground>
                    </a>
                </span>
                <span className="hidden md:inline text-foreground">•</span>
                <span className="text-foreground">© 2026 hirebase</span>
            </div>
        </div>
    </footer>
);

export default function JobsLayout({ children }) {
    return (
        <>
            {children}
            <SimpleFooter />
        </>
    );
}
