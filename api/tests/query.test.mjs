import assert from "node:assert/strict";
import test from "node:test";
import {
  collapseDuplicateRequisitions,
  countryCodeToFtsClause,
  decodeCursor,
  deriveRedirectUrl,
  encodeCursor,
  isAllowedWorkdayLogoBaseUrl,
  isBroadSingleTokenQuery,
  sanitizeFtsQuery,
  sniffImageContentType,
} from "../src/query.ts";

test("cursor round-trip encodes and decodes safely", () => {
  const token = encodeCursor({ s: "2026-12-24T10:00:00Z", i: "abc123" });
  assert.deepEqual(decodeCursor(token), { s: "2026-12-24T10:00:00Z", i: "abc123" });
  assert.equal(decodeCursor("not-valid-base64!!!"), null);
});

test("sanitizeFtsQuery strips operators and detects broad single-token queries", () => {
  assert.equal(sanitizeFtsQuery("Senior Rust* Engineer OR DROP"), '"senior"* AND "rust"* AND "engineer"* AND "or"* AND "drop"*');
  assert.equal(sanitizeFtsQuery("  "), null);
  assert.equal(isBroadSingleTokenQuery("manager"), true);
  assert.equal(isBroadSingleTokenQuery("rust engineer"), false);
});

test("deriveRedirectUrl handles trailing and missing slashes", () => {
  assert.equal(
    deriveRedirectUrl("https://acme.wd1.myworkdayjobs.com/Careers/", "/job/NY/SWE_R1"),
    "https://acme.wd1.myworkdayjobs.com/Careers/job/NY/SWE_R1"
  );
  assert.equal(
    deriveRedirectUrl("https://wd1.myworkdaysite.com/recruiting/tjx/TJX_EXTERNAL", "job/TX/Assoc_R2"),
    "https://wd1.myworkdaysite.com/recruiting/tjx/TJX_EXTERNAL/job/TX/Assoc_R2"
  );
});

test("collapseDuplicateRequisitions merges identical dedup_key postings", () => {
  const base = {
    board_id: "b1",
    company_id: "c1",
    company_slug: "ensign",
    company_name: "Ensign",
    ats_type: "workday",
    title: "RN",
    locations_text: "TX",
    additional_locs: [],
    country_code: "US",
    remote_type: "onsite",
    time_type: "Full time",
    tags: ["healthcare"],
    external_req_id: "R1",
    also_listed_count: 0,
    redirect_url: "https://example.com/1",
    posted_label: "Posted Today",
    posted_approx_at: null,
    sort_at: "2026-12-24T00:00:00Z",
    first_seen_at: "2026-12-24T00:00:00Z",
    is_bootstrap: false,
  };
  const out = collapseDuplicateRequisitions([
    { ...base, id: "1", dedup_key: "dk1" },
    { ...base, id: "2", dedup_key: "dk1" },
    { ...base, id: "3", dedup_key: "dk2" },
    { ...base, id: "4", dedup_key: null },
  ]);
  assert.equal(out.length, 3);
  assert.equal(out[0].also_listed_count, 1);
  assert.equal(out[1].also_listed_count, 0);
});

test("sniffImageContentType detects PNG, JPEG, WebP, SVG and rejects garbage", () => {
  assert.equal(sniffImageContentType(new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])), "image/png");
  assert.equal(sniffImageContentType(new Uint8Array([0xff, 0xd8, 0xff, 0xe0])), "image/jpeg");
  assert.equal(
    sniffImageContentType(new TextEncoder().encode("RIFF0000WEBP")),
    "image/webp"
  );
  assert.equal(sniffImageContentType(new TextEncoder().encode('<svg xmlns="http://www.w3.org/2000/svg"></svg>')), "image/svg+xml");
  assert.equal(sniffImageContentType(new TextEncoder().encode("<html>not an image</html>")), null);
});

test("isAllowedWorkdayLogoBaseUrl allows only https Workday hosts", () => {
  assert.equal(isAllowedWorkdayLogoBaseUrl("https://dlapiper.wd1.myworkdayjobs.com/dlapiper"), true);
  assert.equal(isAllowedWorkdayLogoBaseUrl("https://wd1.myworkdaysite.com/recruiting/tjx/TJX"), true);
  assert.equal(isAllowedWorkdayLogoBaseUrl("http://dlapiper.wd1.myworkdayjobs.com/dlapiper"), false);
  assert.equal(isAllowedWorkdayLogoBaseUrl("https://evil.example.com/assets/logo"), false);
});

test("countryCodeToFtsClause maps ISO codes to FTS5 location filters", () => {
  assert.match(countryCodeToFtsClause("IN") || "", /"india"/);
  assert.match(countryCodeToFtsClause("in") || "", /"bengaluru"/);
  assert.equal(countryCodeToFtsClause("ZZ"), null);
  assert.equal(countryCodeToFtsClause(null), null);
});
