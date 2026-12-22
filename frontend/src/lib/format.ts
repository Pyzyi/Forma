const nf0 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1, minimumFractionDigits: 1 });

export function n(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  return digits === 0 ? nf0.format(v) : digits === 1 ? nf1.format(v) : v.toFixed(digits).replace(".", ",");
}

/** Splits seconds into whole hours and minutes, rounding first (3599 s → 1 h 0 min, never "60 min"). */
export function hm(seconds: number | null | undefined): { h: number; m: number } | null {
  if (!seconds) return null;
  const total = Math.round(seconds / 60);
  return { h: Math.floor(total / 60), m: total % 60 };
}

export function duration(seconds: number | null | undefined): string {
  const t = hm(seconds);
  if (!t) return "–";
  if (t.h === 0) return `${t.m} min`;
  return `${t.h} h ${String(t.m).padStart(2, "0")} min`;
}

export function km(meters: number | null | undefined): string {
  if (!meters) return "–";
  return `${nf1.format(meters / 1000)} km`;
}

export function pace(mps: number | null | undefined): string {
  if (!mps || mps <= 0) return "–";
  const secPerKm = Math.round(1000 / mps);
  return `${Math.floor(secPerKm / 60)}:${String(secPerKm % 60).padStart(2, "0")} /km`;
}

const dayFmt = new Intl.DateTimeFormat("de-DE", { weekday: "long", day: "numeric", month: "long" });
const shortFmt = new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "short" });
const weekdayFmt = new Intl.DateTimeFormat("de-DE", { weekday: "short", day: "numeric", month: "short" });
const timeFmt = new Intl.DateTimeFormat("de-DE", { hour: "2-digit", minute: "2-digit" });

const otherYear = (d: Date) => (d.getFullYear() === new Date().getFullYear() ? "" : String(d.getFullYear()));
/** The year is added when it is not the current one. */
export const longDate = (d: Date) => `${dayFmt.format(d)} ${otherYear(d)}`.trim();
export function shortDate(iso: string): string {
  const d = new Date(iso + "T12:00:00");
  return `${shortFmt.format(d)} ${otherYear(d)}`.trim();
}
export const tsDate = (ts: number) => weekdayFmt.format(new Date(ts * 1000));
export const tsTime = (ts: number) => timeFmt.format(new Date(ts * 1000));

/** Human-readable age of a timestamp. Pass ``nowMs`` from a ticking state to keep the label fresh. */
export function relative(ts: number | null | undefined, nowMs: number = Date.now()): string {
  if (!ts) return "nie";
  const diff = nowMs / 1000 - ts;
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

/** The same as text: readable on a light background, too. */
export function textColor(color: string): string {
  return color.replace(/--c-(good|fair|poor)\b/, "--$1-text");
}

export function zoneOf(score: number | null | undefined): "high" | "medium" | "low" | null {
  if (score === null || score === undefined) return null;
  return score >= 67 ? "high" : score >= 34 ? "medium" : "low";
}

/** Calendar date of a unix timestamp (seconds), e.g. "21.12.2026". */
export function calendarDate(ts: number): string {
  return new Date(ts * 1000).toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" });
}

const pad = (v: number) => String(v).padStart(2, "0");

/** Minutes since midnight → "06:05"; negative values are the evening before. */
export function clockTime(minute: number): string {
  if (minute === 1440) return "24:00";
  const m = ((Math.round(minute) % 1440) + 1440) % 1440;
  return `${pad(Math.floor(m / 60))}:${pad(m % 60)}`;
}

/** Local calendar day as YYYY-MM-DD. */
export const isoDay = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

export function addDays(iso: string, days: number): string {
  const d = new Date(`${iso}T12:00:00`); // noon: unaffected by daylight saving
  d.setDate(d.getDate() + days);
  return isoDay(d);
}

export function dayTitle(iso: string, today: string): string {
  if (iso === today) return "Heute";
  if (iso === addDays(today, -1)) return "Gestern";
  const d = new Date(`${iso}T12:00:00`);
  return `${weekdayFmt.format(d)} ${otherYear(d)}`.trim();
}

/** The ?day= parameter if it is a real past day, otherwise today. */
export function dayParam(query: URLSearchParams, today: string): string {
  const v = query.get("day") ?? "";
  const valid = /^\d{4}-\d{2}-\d{2}$/.test(v) && !Number.isNaN(Date.parse(v)) && addDays(v, 0) === v;
  return valid && v < today ? v : today;
}

const usd2 = new Intl.NumberFormat("de-DE", { style: "currency", currency: "USD" });
const usd4 = new Intl.NumberFormat("de-DE", { style: "currency", currency: "USD", maximumFractionDigits: 4 });
/** Dollars; amounts below ten cents with more digits, a chat answer costs fractions of a cent. */
export const usd = (v: number | null | undefined) => (typeof v !== "number" ? "–" : v > 0 && v < 0.1 ? usd4.format(v) : usd2.format(v));

/** Weights with up to two decimals: plates come in 1.25 kg steps. */
export const kg = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 2 });
