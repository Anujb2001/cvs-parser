/** '2026-07-07 08:15:00' -> '07-07-2026 08:15' (day first, as officers write dates). */
export function fmtTs(ts: string | null | undefined): string {
  if (!ts) return '—';
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(ts);
  return m ? `${m[3]}-${m[2]}-${m[1]} ${m[4]}:${m[5]}` : ts;
}

export const n = (v: number) => v.toLocaleString();

export const km = (metres: number) => (metres >= 1000 ? `${(metres / 1000).toFixed(1)} km` : `${Math.round(metres)} m`);

export const messageOf = (err: unknown) => (err instanceof Error ? err.message : String(err));

function csvCell(value: unknown): string {
  const text = value === null || value === undefined ? '' : String(value);
  // Values come from operator files: never let Excel run one as a formula
  const safe = /^[=+\-@\t\r]/.test(text) && Number.isNaN(Number(text)) ? `'${text}` : text;
  return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

/** Save rows as a CSV file (UTF-8 with BOM, so Excel reads it correctly). */
export function downloadCsv(filename: string, header: string[], rows: unknown[][]): void {
  const text = [header, ...rows].map((r) => r.map(csvCell).join(',')).join('\r\n');
  const url = URL.createObjectURL(new Blob(['\ufeff', text], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = filename.replace(/[^\w.-]+/g, '_');
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** { CDR: 2860, IPDR: 12 } -> 'CDR 2,860 · IPDR 12' */
export const countsText = (records: Partial<Record<string, number>>) =>
  Object.entries(records)
    .map(([type, count]) => `${type} ${n(count ?? 0)}`)
    .join(' · ');
