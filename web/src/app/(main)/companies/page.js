import CompaniesClient from "./CompaniesClient";
import { fetchCompanies } from "@/lib/api";

export const dynamic = "force-dynamic";

const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL || "https://hirebase.xyz").replace(/\/+$/, "");

export const metadata = {
    title: "Companies",
    description: "Browse active global employers indexed directly from public ATS career portals.",
    alternates: {
        canonical: `${SITE_URL}/companies`,
    },
};

export default async function CompaniesPage() {
    const result = await fetchCompanies({ limit: 60 }, { cache: "no-store" }).catch((err) => {
        console.error("Error fetching companies:", err);
        return { companies: [], configured: true, error: err.message };
    });

    return (
        <CompaniesClient
            initialCompanies={result.companies}
            initialConfigured={result.configured !== false}
            initialError={result.error || null}
        />
    );
}
