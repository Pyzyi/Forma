const nf0 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1, minimumFractionDigits: 1 });

export function n(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  return digits === 0 ? nf0.format(v) : digits === 1 ? nf1.format(v) : v.toFixed(digits).replace(".", ",");
}

export function duration(seconds: number | null | undefined): string {
  if (!seconds) return "–";
  const h = Math.floor(seconds / 3600);
  const m = Math.round((seconds % 3600) / 60);
  if (h === 0) return `${m} min`;
  return `${h} h ${String(m).padStart(2, "0")} min`;
}

export function hm(seconds: number | null | undefined): { h: number; m: number } | null {
  if (!seconds) return null;
  return { h: Math.floor(seconds / 3600), m: Math.round((seconds % 3600) / 60) };
}

export function km(meters: number | null | undefined): string {
  if (!meters) return "–";
  return `${nf1.format(meters / 1000)} km`;
}

export function pace(mps: number | null | undefined): string {
  if (!mps || mps <= 0) return "–";
  const secPerKm = 1000 / mps;
  const m = Math.floor(secPerKm / 60);
  const s = Math.round(secPerKm % 60);
  return `${m}:${String(s).padStart(2, "0")} /km`;
}

const dayFmt = new Intl.DateTimeFormat("de-DE", { weekday: "long", day: "numeric", month: "long" });
const shortFmt = new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "short" });
const weekdayFmt = new Intl.DateTimeFormat("de-DE", { weekday: "short", day: "numeric", month: "short" });
const timeFmt = new Intl.DateTimeFormat("de-DE", { hour: "2-digit", minute: "2-digit" });

export const longDate = (d: Date) => dayFmt.format(d);
export const shortDate = (iso: string) => shortFmt.format(new Date(iso + "T12:00:00"));
export const tsDate = (ts: number) => weekdayFmt.format(new Date(ts * 1000));
export const tsTime = (ts: number) => timeFmt.format(new Date(ts * 1000));

export function relative(ts: number | null | undefined): string {
  if (!ts) return "nie";
  const diff = Date.now() / 1000 - ts;
  if (diff < 60) return "gerade eben";
  if (diff < 3600) return `vor ${Math.floor(diff / 60)} Min.`;
  if (diff < 86400) return `vor ${Math.floor(diff / 3600)} Std.`;
  const days = Math.floor(diff / 86400);
  return days === 1 ? "gestern" : `vor ${days} Tagen`;
}

export function avg(values: (number | null | undefined)[]): number | null {
  const v = values.filter((x): x is number => typeof x === "number");
  return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
}

export function last(values: (number | null | undefined)[]): number | null {
  for (let i = values.length - 1; i >= 0; i--) {
    const v = values[i];
    if (typeof v === "number") return v;
  }
  return null;
}

export function zoneColor(zone: string | undefined | null): string {
  return zone === "high" ? "var(--c-good)" : zone === "medium" ? "var(--c-fair)" : zone === "low" ? "var(--c-poor)" : "var(--text-3)";
}

export function zoneOf(score: number | null | undefined): "high" | "medium" | "low" | null {
  if (score === null || score === undefined) return null;
  return score >= 67 ? "high" : score >= 34 ? "medium" : "low";
}
