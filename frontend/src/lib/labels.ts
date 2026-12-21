export const GOALS: Record<string, string> = {
  muscle: "Muskelaufbau",
  strength: "Maximalkraft",
  fat_loss: "Fettabbau",
  endurance: "Ausdauer",
  health: "Gesundheit",
  performance: "Leistung im Sport",
  mobility: "Beweglichkeit",
};

export const SPORTS: Record<string, string> = {
  strength: "Krafttraining",
  running: "Laufen",
  cycling: "Radfahren",
  swimming: "Schwimmen",
  hiit: "HIIT",
  yoga: "Yoga",
  team: "Teamsport",
  hiking: "Wandern",
  other: "Sonstiges",
};

export const LEVELS: Record<string, { label: string; hint: string }> = {
  beginner: { label: "Einsteiger", hint: "unter 1 Jahr strukturiert" },
  intermediate: { label: "Fortgeschritten", hint: "1–3 Jahre" },
  advanced: { label: "Erfahren", hint: "3+ Jahre, gezielte Planung" },
  elite: { label: "Leistungssport", hint: "Wettkampfniveau" },
};

export const EQUIPMENT: Record<string, string> = {
  gym: "Fitnessstudio",
  home_full: "Heimstudio",
  home_basic: "Kurzhanteln & Bänder",
  bodyweight: "Nur Körpergewicht",
};

export const TONES: Record<string, { label: string; hint: string }> = {
  direct: { label: "Direkt", hint: "knapp & fordernd" },
  supportive: { label: "Motivierend", hint: "freundlich & ermutigend" },
  analytical: { label: "Analytisch", hint: "Zahlen & Zusammenhänge" },
};

export const SEX: Record<string, string> = { male: "Männlich", female: "Weiblich", other: "Divers" };

export const FIELD_LABELS: Record<string, string> = {
  nickname: "Anzeigename",
  birth_date: "Geburtsdatum",
  sex: "Geschlecht",
  height_cm: "Größe",
  weight_kg: "Gewicht",
  body_fat_percent: "Körperfett",
  max_hr: "Maximale Herzfrequenz",
  vo2max: "VO2max",
  lactate_threshold_hr: "Laktatschwelle (HF)",
  experience_level: "Trainingserfahrung",
  training_years: "Trainingsjahre",
  goals: "Ziele",
  sports: "Sportarten",
  days_per_week: "Trainingstage pro Woche",
  session_minutes: "Dauer pro Einheit",
  equipment: "Equipment",
  limitations: "Verletzungen & Einschränkungen",
  share_limitations_with_ai: "Einschränkungen mit KI teilen",
  sleep_goal_h: "Schlafziel",
  target_weight_kg: "Zielgewicht",
  coach_tone: "Coaching-Stil",
};

export const MUSCLES: Record<string, string> = {
  abdominals: "Bauch",
  shoulders: "Schultern",
  biceps: "Bizeps",
  triceps: "Trizeps",
  forearms: "Unterarme",
  quadriceps: "Quadrizeps",
  hamstrings: "Beinbeuger",
  calves: "Waden",
  glutes: "Gesäß",
  abductors: "Abduktoren",
  adductors: "Adduktoren",
  lats: "Latissimus",
  upper_back: "Oberer Rücken",
  traps: "Trapez",
  lower_back: "Unterer Rücken",
  chest: "Brust",
  cardio: "Cardio",
  neck: "Nacken",
  full_body: "Ganzkörper",
  other: "Sonstige",
};

export const SOURCE_LABEL: Record<string, string> = { garmin: "Garmin", hevy: "Hevy", manual: "Manuell" };

export const LOAD_STATE: Record<string, { label: string; color: string; hint: string }> = {
  unknown: { label: "Zu wenig Daten", color: "var(--text-3)", hint: "Mindestens 2 Wochen Daten nötig." },
  detraining: { label: "Unterfordert", color: "var(--c-hrv)", hint: "Belastung deutlich unter deinem Durchschnitt." },
  optimal: { label: "Optimal", color: "var(--c-good)", hint: "Belastung im produktiven Bereich." },
  high: { label: "Erhöht", color: "var(--c-fair)", hint: "Mehr Belastung als gewohnt – Erholung im Blick behalten." },
  very_high: { label: "Sehr hoch", color: "var(--c-poor)", hint: "Verletzungsrisiko erhöht – Belastung reduzieren." },
};

export const ZONE_LABEL: Record<string, string> = { high: "Bereit", medium: "Moderat", low: "Erholung nötig" };

/** Garmin's HRV status in plain German. */
export const HRV_STATUS: Record<string, string> = { balanced: "ausgeglichen", unbalanced: "unausgeglichen", low: "niedrig", poor: "schwach" };

/** Label for a key that comes from outside; ignores inherited names such as "constructor". */
export function labelOf(map: Record<string, string>, key: string): string {
  return Object.hasOwn(map, key) ? map[key] : key;
}
