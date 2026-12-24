export type SqlArg = string | number | boolean | null;

export interface SqlRow {
  [key: string]: string | number | null;
}

function httpBase(url: string): string {
  const clean = url.trim().replace(/\/+$/, "");
  if (clean.startsWith("libsql://")) return `https://${clean.slice("libsql://".length)}`;
  if (clean.startsWith("wss://")) return `https://${clean.slice("wss://".length)}`;
  return clean;
}

function encodeArg(val: SqlArg): Record<string, unknown> {
  if (val === null) return { type: "null" };
  if (typeof val === "boolean") return { type: "integer", value: val ? "1" : "0" };
  if (typeof val === "number") {
    return Number.isInteger(val)
      ? { type: "integer", value: String(val) }
      : { type: "float", value: val };
  }
  return { type: "text", value: val };
}

function decodeCell(cell: { type?: string; value?: string | number | null }): string | number | null {
  if (!cell || cell.type === "null" || cell.value === undefined) return null;
  if (cell.type === "integer") return Number(cell.value);
  if (cell.type === "float") return Number(cell.value);
  return String(cell.value);
}

export async function tursoQuery(
  databaseUrl: string,
  authToken: string,
  sql: string,
  args: SqlArg[] = []
): Promise<{ rows: SqlRow[]; rowsRead: number }> {
  const endpoint = `${httpBase(databaseUrl)}/v2/pipeline`;
  const resp = await fetch(endpoint, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${authToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      requests: [
        { type: "execute", stmt: { sql, args: args.map(encodeArg) } },
        { type: "close" },
      ],
    }),
  });
  if (!resp.ok) {
    throw new Error(`Turso HTTP ${resp.status}`);
  }
  const data = (await resp.json()) as {
    results?: Array<{
      type?: string;
      error?: { message?: string; code?: string };
      response?: {
        result?: {
          cols?: Array<{ name: string }>;
          rows?: Array<Array<{ type?: string; value?: string | number | null }>>;
          rows_read?: number;
        };
      };
    }>;
  };
  const first = data.results?.[0];
  if (!first || first.type === "error") {
    throw new Error(first?.error?.message || first?.error?.code || "Turso query error");
  }
  const result = first.response?.result;
  const cols = (result?.cols || []).map((c) => c.name);
  const rows: SqlRow[] = (result?.rows || []).map((rawRow) => {
    const obj: SqlRow = {};
    for (let i = 0; i < cols.length; i += 1) {
      obj[cols[i]] = decodeCell(rawRow[i]);
    }
    return obj;
  });
  return { rows, rowsRead: Number(result?.rows_read || 0) };
}
