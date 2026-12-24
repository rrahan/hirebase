"use client";

import Link from "next/link";

export default function TermsPage() {
    return (
        <div className="selection:bg-[#149F65] selection:text-white w-full font-outfit overflow-x-hidden">
            <div className="mx-auto min-h-screen max-w-5xl lg:border-x">
                <div className="px-4 pt-12 pb-8 border-b border-border">
                    <div className="space-y-4 max-w-2xl">
                        <h1 className="font-bold text-4xl md:text-5xl lg:font-black">Terms of Service</h1>
                        <p className="text-muted-foreground">
                            Simple, fair terms for using hirebase. No legal jargon.
                        </p>
                        <p className="text-muted-foreground text-sm">Last updated: December 24, 2026</p>
                    </div>
                </div>

                <div className="divide-y divide-border">
                    <TermsSection title="1. Acceptance of Terms">
                        <p className="text-muted-foreground">
                            By accessing hirebase, you agree to these Terms of Service. If you disagree with any part,
                            please stop using the service.
                        </p>
                    </TermsSection>

                    <TermsSection title="2. Description of Service">
                        <ul className="list-disc list-inside space-y-2 text-muted-foreground">
                            <li><span className="text-foreground">Metadata indexing</span> — lightweight facts (title, company, location, tags, dates) from public career portals</li>
                            <li><span className="text-foreground">Fast search & filters</span> — edge-cached discovery across active requisitions</li>
                            <li><span className="text-foreground">Direct redirects</span> — every click sends you directly to the employer&apos;s official application page</li>
                        </ul>
                    </TermsSection>

                    <TermsSection title="3. Employer Opt-Out & Intellectual Property">
                        <p className="text-muted-foreground">
                            Trademarks, job titles, and application pages belong to their respective employers. If you
                            represent an employer and would like your career portal removed from our index, email{" "}
                            <a href="mailto:hello@hirebase.xyz" className="text-primary hover:underline">
                                hello@hirebase.xyz
                            </a>{" "}
                            and we will disable polling and delist your board promptly.
                        </p>
                    </TermsSection>

                    <TermsSection title="4. User Conduct">
                        <ul className="list-disc list-inside space-y-2 text-muted-foreground">
                            <li>Do not abuse or overload the API with unauthorized high-rate scraping</li>
                            <li>Do not attempt to disrupt or exploit the platform</li>
                            <li>Use hirebase for legitimate personal job searching</li>
                        </ul>
                    </TermsSection>

                    <TermsSection title="5. Disclaimer & Liability">
                        <p className="text-muted-foreground">
                            hirebase is provided &ldquo;as is&rdquo; without warranties. Although we periodically verify
                            openings and prune removed requisitions, employers may close or alter roles at any time.
                            We are not responsible for external websites or hiring outcomes.
                        </p>
                    </TermsSection>

                    <TermsSection title="6. Contact">
                        <p className="text-muted-foreground">
                            Questions about these terms?{" "}
                            <Link href="/contact" className="text-primary hover:underline">
                                Contact us
                            </Link>{" "}
                            or review our{" "}
                            <Link href="/privacy" className="text-primary hover:underline">
                                Privacy Policy
                            </Link>
                            .
                        </p>
                    </TermsSection>
                </div>

                <div className="h-12" />
            </div>
        </div>
    );
}

function TermsSection({ title, children }) {
    return (
        <div className="px-4 py-8">
            <h2 className="font-semibold text-xl md:text-2xl mb-4 text-foreground">{title}</h2>
            <div className="text-foreground leading-relaxed">{children}</div>
        </div>
    );
}
