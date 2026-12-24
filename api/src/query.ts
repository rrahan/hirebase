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
