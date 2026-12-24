"use client";

import Link from "next/link";

export default function PrivacyPage() {
    return (
        <div className="selection:bg-[#149F65] selection:text-white w-full font-outfit overflow-x-hidden">
            <div className="mx-auto min-h-screen max-w-5xl lg:border-x">
                <div className="px-4 pt-12 pb-8 border-b border-border">
                    <div className="space-y-4 max-w-2xl">
                        <h1 className="font-bold text-4xl md:text-5xl lg:font-black">Privacy Policy</h1>
                        <p className="text-muted-foreground">
                            Your privacy matters. Here is how hirebase handles data with transparency and minimal collection.
                        </p>
                        <p className="text-muted-foreground text-sm">Last updated: December 24, 2026</p>
                    </div>
                </div>

                <div className="divide-y divide-border">
                    <PolicySection title="1. Information We Handle">
                        <p className="mb-4">We collect the minimum needed to serve job search queries:</p>
                        <ul className="list-disc list-inside space-y-2 text-muted-foreground">
                            <li><span className="text-foreground">Search filters and queries</span> — processed at the edge to return matching job metadata</li>
                            <li><span className="text-foreground">Contact messages</span> — only if you email us directly</li>
                        </ul>
                    </PolicySection>

                    <PolicySection title="2. What We Don't Do">
                        <ul className="list-disc list-inside space-y-2 text-muted-foreground">
                            <li><span className="text-foreground">No accounts or resumes</span> — browse and click straight to employer sites without signing up</li>
                            <li><span className="text-foreground">No tracking cookies</span> — we do not follow you across websites</li>
                            <li><span className="text-foreground">No data selling</span> — we never sell user data to recruiters or third parties</li>
                            <li><span className="text-foreground">No full job-description storage</span> — only lightweight metadata and external redirect links</li>
                        </ul>
                    </PolicySection>

                    <PolicySection title="3. External Employer Portals">
                        <p className="text-muted-foreground">
                            Clicking any role opens the employer&apos;s official career site in a new tab. Those sites operate
                            under their own privacy policies and terms, which govern any application you submit.
                        </p>
                    </PolicySection>

                    <PolicySection title="4. Changes & Contact">
                        <p className="text-muted-foreground">
                            We may update this policy as the platform evolves. Questions or requests?{" "}
                            <Link href="/contact" className="text-primary hover:underline">
                                Reach out to us
                            </Link>
                            .
                        </p>
                    </PolicySection>
                </div>

                <div className="h-12" />
            </div>
        </div>
    );
}

function PolicySection({ title, children }) {
    return (
        <div className="px-4 py-8">
            <h2 className="font-semibold text-xl md:text-2xl mb-4 text-foreground">{title}</h2>
            <div className="text-foreground leading-relaxed">{children}</div>
        </div>
    );
}
