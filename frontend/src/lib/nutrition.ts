import type { NutritionAverage, NutritionDay } from "./types";

export const MACROS = [
  { key: "protein_g", label: "Eiweiß", kcal: 4, color: "var(--c-load)" },
  { key: "carbs_g", label: "Kohlenhydrate", kcal: 4, color: "var(--c-activity)" },
  { key: "fat_g", label: "Fett", kcal: 9, color: "var(--c-stress)" },
] as const;

/** Share of the energy in percent; adds up to 100 by definition, unlike a comparison with the calories. */
export function energyShares(x: NutritionAverage | NutritionDay): number[] {
  const parts = MACROS.map((m) => (x[m.key] ?? 0) * m.kcal);
  const total = parts.reduce((a, b) => a + b, 0);
  return parts.map((p) => (total ? Math.round((p / total) * 100) : 0));
}
