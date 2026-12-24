import "./globals.css";
import { ThemeProvider } from "@/components/ThemeProvider";
import MaintenancePage from "@/components/maintenance";
import { ToastProvider } from "@/components/ui/toast";
import { OrganizationSchema, WebSiteSchema } from "@/components/structured-data";

const MAINTENANCE_MODE = process.env.NEXT_PUBLIC_MAINTENANCE_MODE === "true";
const SITE_URL = process.env.NEXT_PUBLIC_SITE_URL || "https://hirebase.xyz";

export const metadata = {
  metadataBase: new URL(SITE_URL),
  title: {
    default: "hirebase - direct jobs from official career portals",
    template: "%s | hirebase",
  },
  description:
    "Global job aggregator indexing live roles directly from public employer career portals. Fast metadata search, zero middlemen, direct apply redirects.",
  keywords: [
    "global job aggregator",
    "direct company jobs",
    "workday jobs",
    "official career portals",
    "remote jobs",
    "software engineer jobs",
    "enterprise jobs",
    "ATS job search",
    "fresh job postings",
  ],
  authors: [{ name: "hirebase" }],
  creator: "hirebase",
  publisher: "hirebase",
  robots: {
    index: true,
    follow: true,
    googleBot: {
      index: true,
      follow: true,
      "max-video-preview": -1,
      "max-image-preview": "large",
      "max-snippet": -1,
    },
  },
  openGraph: {
    type: "website",
    locale: "en_US",
    url: SITE_URL,
    siteName: "hirebase",
    title: "hirebase - direct jobs from official career portals",
    description:
      "Search fresh roles from thousands of official employer career portals worldwide and apply straight at the source.",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "hirebase - direct jobs from official career portals",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "hirebase - direct jobs from official career portals",
    description:
      "Fresh job listings sourced directly from employer career portals. Zero middlemen, direct apply links.",
    images: ["/og-image.png"],
  },
  alternates: {
    canonical: SITE_URL,
  },
};

export default function RootLayout({ children }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <link rel="manifest" href="/manifest.json" />
        <meta name="theme-color" content="#149F65" />
        <meta name="mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
      </head>
      <body className="antialiased">
        <OrganizationSchema />
        <WebSiteSchema />

        <ThemeProvider
          attribute="class"
          defaultTheme="dark"
          enableSystem
          disableTransitionOnChange
        >
          <ToastProvider position="bottom-right">
            {MAINTENANCE_MODE ? <MaintenancePage /> : children}
          </ToastProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
