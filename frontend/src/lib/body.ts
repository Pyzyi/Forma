import { addDays } from "./format";
import type { BodyMetric, BodyPoint, FatMethod, GirthKey } from "./types";

/** Range “Alles” in days: reaches back further than any entry. */
export const ALL = 36_500;

export const GIRTHS: { key: GirthKey; label: string; how: string }[] = [
  { key: "neck_cm", label: "Hals", how: "Knapp unter dem Kehlkopf, Kopf gerade." },
  { key: "shoulder_cm", label: "Schultern", how: "Um die breiteste Stelle, Arme hängen lassen." },
  { key: "chest_cm", label: "Brust", how: "Auf Höhe der Brustwarzen, normal ausgeatmet." },
  { key: "waist_cm", label: "Taille", how: "An der schmalsten Stelle, nicht einziehen." },
  { key: "abdomen_cm", label: "Bauch", how: "Auf Höhe des Bauchnabels, entspannt ausgeatmet." },
  { key: "hips_cm", label: "Hüfte", how: "Um die breiteste Stelle des Gesäßes." },
  { key: "left_arm_cm", label: "Oberarm links", how: "Dickste Stelle, immer gleich angespannt oder immer locker." },
  { key: "right_arm_cm", label: "Oberarm rechts", how: "Wie links." },
  { key: "left_forearm_cm", label: "Unterarm links", how: "Dickste Stelle." },
  { key: "right_forearm_cm", label: "Unterarm rechts", how: "Dickste Stelle." },
  { key: "left_thigh_cm", label: "Oberschenkel links", how: "Dickste Stelle, Gewicht auf beiden Beinen." },
  { key: "right_thigh_cm", label: "Oberschenkel rechts", how: "Wie links." },
  { key: "left_calf_cm", label: "Wade links", how: "Dickste Stelle im Stehen." },
  { key: "right_calf_cm", label: "Wade rechts", how: "Dickste Stelle im Stehen." },
];

export const METRICS: Partial<Record<BodyMetric, { label: string; unit: string; digits: number }>> = {
  weight_kg: { label: "Gewicht", unit: "kg", digits: 1 },
  fat_percent: { label: "Körperfett", unit: "%", digits: 1 },
  muscle_mass_kg: { label: "Muskelmasse", unit: "kg", digits: 1 },
  lean_mass_kg: { label: "Fettfreie Masse", unit: "kg", digits: 1 },
  water_percent: { label: "Körperwasser", unit: "%", digits: 1 },
  visceral_fat: { label: "Viszeralfett", unit: "Stufe", digits: 0 },
  systolic: { label: "Blutdruck oben", unit: "mmHg", digits: 0 },
  diastolic: { label: "Blutdruck unten", unit: "mmHg", digits: 0 },
  pulse: { label: "Puls bei der Messung", unit: "/min", digits: 0 },
  ...Object.fromEntries(GIRTHS.map((g) => [g.key, { label: g.label, unit: "cm", digits: 1 }])),
};

export const FAT_METHODS: Record<FatMethod, string> = { scale: "Waage", caliper: "Hautfaltenmessung", dexa: "DEXA-Scan", tape: "Umfänge (Formel)" };

/** One slot per calendar day, so gaps between measurements keep their true width. */
export function perDay(points: BodyPoint[], from: string, to: string): { labels: string[]; values: (number | null)[] } {
  const known = new Map(points);
  const labels: string[] = [];
  for (let day = from; day <= to && labels.length < 40_000; day = addDays(day, 1)) labels.push(day);
  return { labels, values: labels.map((d) => known.get(d) ?? null) };
}

/** “80,4” or “80.4” → 80.4; null for an empty field, NaN for anything else. */
export function parseNumber(text: string): number | null {
  const t = text.trim().replace(/\s/g, "");
  if (!t) return null;
  if (/^[1-9]\d{0,2}\.\d{3}$/.test(t)) return NaN; // “1.200”: 1200 or 1,2? Better ask.
  return /^\d+([.,]\d+)?$/.test(t) ? Number(t.replace(",", ".")) : NaN;
}

/** All decimals, German comma: laboratory values keep the precision of the report. */
export function exact(v: number | null | undefined): string {
  if (typeof v !== "number") return "";
  const s = String(v);
  return (s.includes("e-") ? v.toFixed(12).replace(/0+$/, "") : s).replace(".", ",");
}

export function signed(v: number, digits = 1): string {
  const s = Math.abs(v).toFixed(digits).replace(".", ",");
  return Number(v.toFixed(digits)) === 0 ? `±${s}` : `${v > 0 ? "+" : "−"}${s}`;
}
