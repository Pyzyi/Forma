import { addDays, dayTitle, isoDay, kg, n, shortDate } from "./format";
import type { PlannedExercise } from "./types";

export const WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"];
export const MAX_SEQUENCE = 14;

/** "Heute", "Morgen", "Mi. 23. Dez." – or "Als Nächstes" in a fixed order, which has no date. */
export function whenLabel(date: string | null, nowMs: number): string {
  if (!date) return "Als Nächstes";
  const today = isoDay(new Date(nowMs));
  return date === addDays(today, 1) ? "Morgen" : dayTitle(date, today);
}

const sets = (count: number) => `${count} ${count === 1 ? "Satz" : "Sätze"}`;

/** Seconds as "45 s" or "2:30 min". */
const time = (s: number) => (s < 60 ? `${s} s` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} min`);

function amount(x: { weight_kg?: number | null; duration_s?: number | null; distance_m?: number | null }, reps: string): string {
  return [x.weight_kg ? `${kg.format(x.weight_kg)} kg` : "", reps, x.duration_s ? time(x.duration_s) : "", x.distance_m ? `${n(x.distance_m)} m` : ""].filter(Boolean).join(" × ");
}

/** What the routine asks for, e.g. "3 Sätze · 80 kg × 6–8". */
export function planned(ex: PlannedExercise): string {
  const reps = !ex.reps_max ? "" : ex.reps_min === ex.reps_max ? `${ex.reps_max}` : `${ex.reps_min}–${ex.reps_max}`;
  const load = amount(ex, reps && !ex.weight_kg ? `${reps} Wdh.` : reps);
  return [ex.sets ? sets(ex.sets) : "", load].filter(Boolean).join(" · ");
}

/** The best set of the last time, e.g. "82,5 kg × 8" and its date. */
export function lastTime(ex: PlannedExercise): { load: string; date: string } | null {
  if (!ex.last) return null;
  const reps = ex.last.reps ? `${ex.last.reps}${ex.last.weight_kg ? "" : " Wdh."}` : "";
  return { load: amount(ex.last, reps) || sets(ex.last.sets), date: shortDate(ex.last.date) };
}
