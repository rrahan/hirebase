import type { JobCardDto } from "./types.ts";

export interface Cursor {
  s: string; // sort_at
  i: string; // id
}

export function encodeCursor(cursor: Cursor): string {
  const json = JSON.stringify(cursor);
  return btoa(json).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}

export function decodeCursor(raw: string | null): Cursor | null {
  if (!raw) return null;
  try {
    const norm = raw.replaceAll("-", "+").replaceAll("_", "/");
    const parsed = JSON.parse(atob(norm)) as Partial<Cursor>;
    if (typeof parsed.s === "string" && typeof parsed.i === "string") {
      return { s: parsed.s, i: parsed.i };
    }
    return null;
  } catch {
    return null;
  }
}

export function sanitizeFtsQuery(raw: string | null): string | null {
  if (!raw) return null;
  const tokens = raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9\s+#.-]+/g, " ")
    .split(/\s+/)
    .map((t) => t.replace(/^[.-]+|[.-]+$/g, ""))
    .filter((t) => t.length >= 2)
    .slice(0, 6);
  if (tokens.length === 0) return null;
  // Quote tokens to prevent FTS5 operator injection and append prefix wildcard
  return tokens.map((t) => `"${t.replaceAll('"', "")}"*`).join(" AND ");
}

export function isBroadSingleTokenQuery(raw: string | null): boolean {
  if (!raw) return false;
  const tokens = raw.trim().split(/\s+/).filter((t) => t.length >= 2);
  return tokens.length === 1;
}

export function deriveRedirectUrl(baseUrl: string, externalPath: string): string {
  const cleanBase = baseUrl.replace(/\/+$/, "");
  const cleanPath = externalPath.startsWith("/") ? externalPath : `/${externalPath}`;
  return `${cleanBase}${cleanPath}`;
}

export function collapseDuplicateRequisitions(jobs: JobCardDto[]): JobCardDto[] {
  const grouped = new Map<string, JobCardDto>();
  const ordered: JobCardDto[] = [];
  for (const job of jobs) {
    if (!job.dedup_key) {
      ordered.push(job);
      continue;
    }
    const existing = grouped.get(job.dedup_key);
    if (existing) {
      existing.also_listed_count += 1;
      continue;
    }
    const copy: JobCardDto = { ...job, also_listed_count: 0 };
    grouped.set(job.dedup_key, copy);
    ordered.push(copy);
  }
  return ordered;
}

export function escapeXml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&apos;");
}

/**
 * Sniff image MIME type from magic bytes so Workday `/assets/logo` responses
 * mistakenly served as `text/plain` with `nosniff` still render safely in browsers.
 */
export function sniffImageContentType(bytes: Uint8Array): string | null {
  if (bytes.length >= 8 && bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47 && bytes[4] === 0x0d && bytes[5] === 0x0a && bytes[6] === 0x1a && bytes[7] === 0x0a) {
    return "image/png";
  }
  if (bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) {
    return "image/jpeg";
  }
  if (bytes.length >= 6 && bytes[0] === 0x47 && bytes[1] === 0x49 && bytes[2] === 0x46 && bytes[3] === 0x38) {
    return "image/gif";
  }
  if (
    bytes.length >= 12 &&
    bytes[0] === 0x52 && bytes[1] === 0x49 && bytes[2] === 0x46 && bytes[3] === 0x46 &&
    bytes[8] === 0x57 && bytes[9] === 0x45 && bytes[10] === 0x42 && bytes[11] === 0x50
  ) {
    return "image/webp";
  }
  if (bytes.length >= 4) {
    const head = new TextDecoder("utf-8", { fatal: false })
      .decode(bytes.subarray(0, 256))
      .trimStart()
      .toLowerCase();
    if (head.startsWith("<svg") || (head.startsWith("<?xml") && head.includes("<svg"))) {
      return "image/svg+xml";
    }
  }
  return null;
}

export function isAllowedWorkdayLogoBaseUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== "https:") return false;
    const host = parsed.hostname.toLowerCase();
    return host.endsWith(".myworkdayjobs.com") || host.endsWith(".myworkdaysite.com");
  } catch {
    return false;
  }
}

const COUNTRY_FTS_TERMS: Record<string, string[]> = {
  US: ['"united states"', '"usa"'],
  IN: ['"india"', '"bengaluru"', '"bangalore"', '"hyderabad"', '"mumbai"', '"pune"', '"chennai"', '"noida"', '"gurugram"', '"gurgaon"'],
  GB: ['"united kingdom"', '"uk"', '"london"', '"england"', '"scotland"'],
  CA: ['"canada"', '"toronto"', '"vancouver"', '"montreal"', '"ottawa"'],
  DE: ['"germany"', '"deutschland"', '"berlin"', '"munich"', '"frankfurt"'],
  AU: ['"australia"', '"sydney"', '"melbourne"', '"brisbane"'],
  SG: ['"singapore"'],
  NL: ['"netherlands"', '"amsterdam"', '"rotterdam"'],
  IE: ['"ireland"', '"dublin"'],
  FR: ['"france"', '"paris"'],
  CH: ['"switzerland"', '"zurich"', '"geneva"'],
  SE: ['"sweden"', '"stockholm"'],
  PL: ['"poland"', '"warsaw"', '"krakow"'],
  ES: ['"spain"', '"madrid"', '"barcelona"'],
  JP: ['"japan"', '"tokyo"'],
  BR: ['"brazil"', '"brasil"', '"sao paulo"'],
};

/**
 * Map an ISO country code to an FTS5 `locations_text` clause so country filtering works
 * immediately on bootstrapped jobs whose `country_code` column was not detail-enriched.
 */
export function countryCodeToFtsClause(countryCode: string | null): string | null {
  if (!countryCode) return null;
  const terms = COUNTRY_FTS_TERMS[countryCode.trim().toUpperCase()];
  if (!terms || terms.length === 0) return null;
  return `locations_text : (${terms.join(" OR ")})`;
}
