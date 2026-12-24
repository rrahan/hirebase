const API_BASE_URL = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/+$/, "");
const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL || "https://hirebase.xyz").replace(/\/+$/, "");

function escapeXml(value) {
    return String(value)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&apos;");
}

export async function GET() {
    let entries = [];
    const today = new Date().toISOString().split("T")[0];

    if (API_BASE_URL) {
        try {
            const response = await fetch(`${API_BASE_URL}/api/companies?limit=100`, {
                next: { revalidate: 3600 },
            });
            if (response.ok) {
                const data = await response.json();
                const companies = Array.isArray(data.companies) ? data.companies : [];
                entries = companies.map((company) => ({
                    url: `${SITE_URL}/companies/${encodeURIComponent(company.slug)}`,
                    lastModified: today,
                }));
            }
        } catch (error) {
            console.error("Error fetching companies for sitemap:", error);
        }
    }

    const xml = `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${entries
            .map(
                (entry) => `  <url>
    <loc>${escapeXml(entry.url)}</loc>
    <lastmod>${entry.lastModified}</lastmod>
    <changefreq>daily</changefreq>
    <priority>0.7</priority>
  </url>`
            )
            .join("\n")}
</urlset>`;

    return new Response(xml, {
        headers: {
            "Content-Type": "application/xml",
            "Cache-Control": "public, max-age=3600, s-maxage=3600",
        },
    });
}
