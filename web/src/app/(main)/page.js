"use client";

import { useEffect } from "react";
import Link from "next/link";
import { LayoutGroup, motion } from "motion/react";
import TextRotate from "@/components/fancy/text/text-rotate";
import { TextHighlighter } from "@/components/fancy/text/text-highlighter";
import { RaisedButton } from "@/components/ui/raised-button";
import { FeatureSection } from "@/components/feature-section";
import { CallToAction } from "@/components/cta";
import { fetchStats } from "@/lib/api";

export default function Home() {
  useEffect(() => {
    fetchStats({ priority: "low" }).catch(() => {});
  }, []);

  return (
    <div className="flex flex-col overflow-x-hidden">
      {/* Crawlable heading/summary for search engines */}
      <div className="sr-only" aria-hidden="true">
        <h1>Global Direct Jobs from Official Employer Career Portals | hirebase</h1>
        <p>
          Search fresh openings pulled directly from thousands of public ATS career boards worldwide.
          Zero middlemen, zero stale descriptions — click any role to apply directly on the employer site.
        </p>
      </div>

      {/* Hero Section */}
      <section className="relative overflow-hidden md:min-h-[calc(100vh-64px)] flex flex-col">
        <div className="mx-auto max-w-6xl px-6 pt-8 md:pt-12 shrink-0">
          <div className="mx-auto max-w-3xl text-center">
            <h1 className="flex items-center justify-center text-2xl sm:text-3xl md:text-4xl lg:text-5xl font-sans font-semibold px-2">
              <LayoutGroup>
                <motion.div className="flex flex-wrap md:flex-nowrap md:whitespace-nowrap justify-center items-center gap-x-1 sm:gap-x-2" layout>
                  <motion.span
                    className="selection:bg-[#149F65] pt-0.5 sm:pt-1 md:pt-2 text-foreground font-outfit"
                    layout
                    transition={{ type: "spring", damping: 30, stiffness: 400 }}
                  >
                    Where
                  </motion.span>
                  <TextRotate
                    texts={[
                      "engineers",
                      "visionaries",
                      "designers",
                      "analysts",
                      "strategists",
                      "operators",
                      "leaders",
                      "builders",
                      "experts",
                    ]}
                    mainClassName="font-outfit selection:bg-[#149F65] text-foreground px-1.5 sm:px-2 md:px-3 bg-[#149F65] overflow-hidden py-0.5 sm:py-1 md:py-2 justify-center rounded-md sm:rounded-lg"
                    staggerFrom={"last"}
                    initial={{ y: "100%" }}
                    animate={{ y: 0 }}
                    exit={{ y: "-120%" }}
                    staggerDuration={0.025}
                    splitLevelClassName="overflow-hidden pb-0.5 sm:pb-1 md:pb-1"
                    transition={{ type: "spring", damping: 30, stiffness: 400 }}
                    rotationInterval={2000}
                  />
                  <motion.span
                    className="selection:bg-[#149F65] font-outfit pt-0.5 sm:pt-1 md:pt-2 text-foreground"
                    layout
                    transition={{ type: "spring", damping: 30, stiffness: 400 }}
                  >
                    find their next move.
                  </motion.span>
                </motion.div>
              </LayoutGroup>
            </h1>

            <p className="selection:bg-[#149F65] selection:text-white mt-4 font-outfit text-base text-muted-foreground md:text-lg">
              Fresh roles indexed straight from thousands of official employer career portals.
              <br className="hidden sm:block" />
              No reposted clutter — click through to apply at the source.
            </p>

            <div className="mt-4 md:mt-6 flex flex-col items-center justify-center gap-3 sm:flex-row">
              <Link href="/jobs">
                <RaisedButton color="#107A4D" className="h-10 md:h-12 rounded-lg px-6 md:px-8 text-sm md:text-base select-none font-outfit">
                  Browse Jobs
                </RaisedButton>
              </Link>
              <Link
                href="/companies"
                className="inline-flex h-10 md:h-12 items-center justify-center rounded-lg border border-border px-6 text-sm md:text-base font-medium font-outfit text-foreground hover:bg-secondary/60 transition-colors"
              >
                Explore Companies
              </Link>
            </div>
          </div>
        </div>

        {/* Hero Image - Full Width at Bottom */}
        <div
          className="mt-8 md:mt-auto w-full select-none"
          onContextMenu={(e) => e.preventDefault()}
        >
          <picture>
            <source media="(min-width: 1024px)" srcSet="/hero-2.webp" />
            <source media="(min-width: 640px)" srcSet="/hero-1.webp" />
            <source srcSet="/hero-3.webp" />
            <img
              src="/hero-1.webp"
              alt="hirebase job aggregator interface showing live job openings from global employer career portals"
              className="w-full h-auto pointer-events-none invert dark:invert-0"
              draggable="false"
            />
          </picture>
        </div>
        <br />
        <div className="w-screen relative left-1/2 right-1/2 -mx-[50vw] border-b border-border" />
      </section>

      <section className="selection:bg-[#149F65] selection:text-white min-h-screen place-content-center font-outfit pt-8 md:pt-0">
        <FeatureSection />
      </section>

      <section className="relative mx-auto max-w-3xl">
        <div className="w-screen relative left-1/2 right-1/2 -mx-[50vw] border-b border-border" />
      </section>

      {/* About Section */}
      <section className="py-24 relative overflow-x-hidden">
        <div className="mx-auto max-w-2xl px-6 relative z-10">
          <div className="absolute left-0 -top-24 -bottom-24 w-px bg-border hidden md:block" />
          <div className="absolute right-0 -top-24 -bottom-24 w-px bg-border hidden md:block" />

          <h2 className="selection:bg-[#149F65] text-3xl md:text-4xl font-bold tracking-tight mb-12 font-outfit">
            Why hirebase?
          </h2>

          <div className="selection:bg-[#149F65] selection:text-white text-lg md:text-xl leading-relaxed space-y-6 text-muted-foreground font-outfit text-justify">
            <p>
              Finding newly posted roles shouldn&apos;t mean checking hundreds of career portals by hand.{" "}
              <TextHighlighter
                className="rounded-[0.3em] px-1 text-primary-foreground"
                transition={{ type: "spring", duration: 1, delay: 0.4, bounce: 0 }}
                highlightColor="#149F65"
                useInViewOptions={{ once: true, initial: false, amount: 0.3 }}
              >
                We built hirebase as a direct index.
              </TextHighlighter>
            </p>

            <p>
              Generic job boards are full of{" "}
              <TextHighlighter
                className="rounded-[0.3em] px-1 text-primary-foreground"
                transition={{ type: "spring", duration: 1, delay: 0.4, bounce: 0 }}
                highlightColor="#149F65"
                useInViewOptions={{ once: true, initial: false, amount: 0.3 }}
              >
                reposted listings and expired links.
              </TextHighlighter>{" "}
              We go straight to public ATS career sites, track posting velocity, and detect closures with
              two-strike verification so dead requisitions fall out of the feed quickly.
            </p>

            <p>
              We store only lightweight job metadata — title, company, location, work mode, and tags — never
              bloated copies of job descriptions.{" "}
              <TextHighlighter
                className="rounded-[0.3em] px-1 text-primary-foreground"
                transition={{ type: "spring", duration: 1, delay: 0.4, bounce: 0 }}
                highlightColor="#149F65"
                useInViewOptions={{ once: true, initial: false, amount: 0.5 }}
              >
                Every click takes you straight to the employer.
              </TextHighlighter>{" "}
              Workday boards are live first, with more public ATS connectors designed to plug in next.
            </p>
          </div>
        </div>
      </section>

      {/* CTA Section */}
      <section className="border-t border-border">
        <div className="flex items-center justify-center py-10 font-outfit">
          <CallToAction />
        </div>
      </section>
      <div className="border-b-2 border-border" />
    </div>
  );
}
