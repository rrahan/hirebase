// Organization, WebSite, Breadcrumb, and FAQPage structured data for SEO.
// Note: JobPosting schema is intentionally omitted because hirebase indexes
// lightweight job metadata and redirects directly to official employer portals
// without storing or rendering full job descriptions.

const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL || "https://hirebase.xyz").replace(/\/+$/, "");

export function OrganizationSchema() {
    const jsonLd = {
        "@context": "https://schema.org",
        "@type": "Organization",
        "@id": `${SITE_URL}/#organization`,
        name: "hirebase",
        url: SITE_URL,
        logo: {
            "@type": "ImageObject",
            url: `${SITE_URL}/logo.svg`,
            width: 512,
            height: 512,
        },
        description:
            "Global job aggregator indexing live roles directly from public employer career portals and redirecting candidates straight to the source.",
        foundingDate: "2025",
        knowsAbout: [
            "Job Aggregation",
            "Global Tech Jobs",
            "Enterprise Career Portals",
            "Direct Employer Applications",
        ],
    };

    return (
        <script
            type="application/ld+json"
            dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
        />
    );
}

export function WebSiteSchema() {
    const jsonLd = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "@id": `${SITE_URL}/#website`,
        name: "hirebase",
        url: SITE_URL,
        description:
            "Fast, metadata-first job search across thousands of official employer career portals worldwide.",
        publisher: {
            "@id": `${SITE_URL}/#organization`,
        },
        potentialAction: {
            "@type": "SearchAction",
            target: {
                "@type": "EntryPoint",
                urlTemplate: `${SITE_URL}/jobs?q={search_term_string}`,
            },
            "query-input": "required name=search_term_string",
        },
        inLanguage: "en",
    };

    return (
        <script
            type="application/ld+json"
            dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
        />
    );
}

export function BreadcrumbSchema({ items }) {
    const jsonLd = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        itemListElement: items.map((item, index) => ({
            "@type": "ListItem",
            position: index + 1,
            name: item.name,
            item: item.url,
        })),
    };

    return (
        <script
            type="application/ld+json"
            dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
        />
    );
}

export function FAQPageSchema({ faqs }) {
    const jsonLd = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        mainEntity: faqs.map((faq) => ({
            "@type": "Question",
            name: faq.question,
            acceptedAnswer: {
                "@type": "Answer",
                text: faq.answer,
            },
        })),
    };

    return (
        <script
            type="application/ld+json"
            dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
        />
    );
}
