export type Zone = "high" | "medium" | "low";

export interface AuthState {
  has_user: boolean;
  authenticated: boolean;
  onboarding_complete: boolean;
  demo: boolean;
}

export interface ProfileField {
  value: unknown;
  source: "garmin" | "hevy" | "manual" | null;
  overridden: boolean;
  synced_value: unknown;
  synced_source: string | null;
}

export interface ProfileView {
  fields: Record<string, ProfileField>;
  missing_required: string[];
  options: { goals: string[]; sports: string[] };
}

export interface SourceState {
  connected: boolean;
  last_success: number | null;
  last_attempt: number | null;
  needs_reauth: boolean;
  last_error: string | null;
}

export interface Connections {
  garmin: SourceState & { key_expires_at: number | null };
  hevy: SourceState;
  openrouter: { connected: boolean; model: string | null };
}

export interface Recovery {
  score: number;
  zone: Zone;
  components: Partial<Record<"hrv" | "rhr" | "sleep", number>>;
}

export interface Sleep {
  total_s?: number;
  deep_s?: number;
  light_s?: number;
  rem_s?: number;
  awake_s?: number;
  score?: number;
  start?: string;
  end?: string;
  avg_hr?: number;
  spo2_avg?: number;
  awakenings?: number;
  respiration_avg?: number;
}

/** [minute since midnight, value] */
export type Point = [number, number];

export interface Band {
  kind: "sleep" | "strength" | "cardio";
  title: string;
  start: number;
  end: number;
  id?: string;
}

export interface DayEvent {
  type: "sleep" | "nap" | "activity" | "stress" | "recovery";
  start: number;
  minutes: number;
  impact?: number;
}

export interface DayView {
  date: string;
  summary: Record<string, number | undefined>;
  sleep: Sleep | null;
  sleep_goal_h: number;
  hrv: Dashboard["hrv"];
  recovery: Recovery | null;
  course: { hr: Point[]; bb: Point[]; hrv: Point[]; steps_hourly: (number | null)[] };
  events: DayEvent[];
  bands: Band[];
  hr_stats: { min: number; max: number; latest: Point } | null;
  resting_hr_week: number | null;
  zones: { max_hr: number; minutes: number[] } | null;
}

export interface AiCosts {
  account: { total: number | null; day: number | null; week: number | null; month: number | null; limit: number | null; limit_remaining: number | null; limit_reset: "daily" | "weekly" | "monthly" | null } | null;
  error: string | null;
  days: string[];
  per_day: number[];
  month: Record<"chat" | "brief", { requests: number; usd: number }>;
  recorded: boolean;
}

export interface Session {
  id: string;
  kind: "strength" | "cardio";
  sources: string[];
  title: string;
  activity_type?: string;
  start_ts: number;
  duration_s?: number;
  distance_m?: number;
  tonnage_kg?: number;
  work_sets?: number;
  exercise_count?: number;
  avg_hr?: number;
  max_hr?: number;
  calories?: number;
  training_load?: number;
  aerobic_te?: number;
  anaerobic_te?: number;
  elevation_gain_m?: number;
  avg_speed_mps?: number;
}

export interface SetRow {
  type?: string;
  weight_kg?: number;
  reps?: number;
  distance_m?: number;
  duration_s?: number;
  rpe?: number;
}

export interface SessionDetail extends Session {
  exercises?: { title: string; muscle?: string; sets: SetRow[]; volume_kg: number; best_e1rm: number | null }[];
}

export interface Load {
  acute: number;
  chronic: number;
  ratio: number | null;
  state: "unknown" | "detraining" | "optimal" | "high" | "very_high";
  today: number;
}

export interface Dashboard {
  date: string;
  recovery: Recovery | null;
  recovery_series: (number | null)[];
  vo2max: number | null;
  load: Load;
  sleep: Sleep | null;
  sleep_goal_h: number;
  hrv: { last_night?: number; weekly_avg?: number; status?: string; baseline_low?: number; baseline_high?: number } | null;
  resting_hr: number | null;
  steps: number | null;
  step_goal: number | null;
  calories_total: number | null;
  calories_active: number | null;
  stress_avg: number | null;
  body_battery: Partial<Record<"high" | "low" | "latest" | "charged" | "drained", number | null>>;
  spo2_avg: number | null;
  respiration_avg: number | null;
  intensity_minutes_week: number;
  series_days: string[];
  series: Record<"hrv" | "resting_hr" | "sleep_h" | "steps" | "stress", (number | null)[]>;
  recent_sessions: Session[];
  has_data: boolean;
  course: { hr: Point[]; bb: Point[]; hr_latest: Point | null; bands: Band[] };
  training_plan: PlanNext | null;
}

interface PlannedSet {
  type: "normal" | "warmup" | "dropset" | "failure";
  weight_kg?: number;
  reps_min?: number;
  reps_max?: number;
  distance_m?: number;
  duration_s?: number;
}

export interface Routine {
  id: string;
  title: string;
  folder?: string;
  exercises: { title: string; rest_s?: number; sets: PlannedSet[] }[];
}

/** An exercise of the next training: what is planned and what was lifted last time. */
export interface PlannedExercise {
  title: string;
  sets: number;
  reps_min: number | null;
  reps_max: number | null;
  weight_kg: number | null;
  duration_s: number | null;
  distance_m: number | null;
  last: { date: string; sets: number; weight_kg?: number; reps?: number; duration_s?: number; distance_m?: number } | null;
}

export interface NextTraining {
  /** Null in a fixed order: the user picks the day. */
  date: string | null;
  /** Index in the plan's week or sequence. */
  place: number;
  routine_id: string;
  title: string;
  exercises: PlannedExercise[];
}

export type PlanNext =
  | { planned: false }
  | {
      planned: true;
      kind: "week" | "sequence";
      rest_today: boolean;
      /** A planned routine was deleted in Hevy. */
      missing: boolean;
      done_today: string[];
      outline: { weekday: number | null; title: string }[];
      upcoming: NextTraining[];
    };

export type Plan = { kind: "week"; week: (string | null)[] } | { kind: "sequence"; sequence: string[] };

export interface PlanData {
  hevy: boolean;
  synced_at: number | null;
  error: string | null;
  routines: Routine[];
  plan: Plan | null;
  suggestion: (Plan & { clear: boolean }) | null;
  next: PlanNext | null;
}

export interface Trends {
  days: string[];
  [metric: string]: (number | null)[] | string[];
}

export interface Strength {
  weeks: string[];
  tonnage: number[];
  sessions: number[];
  muscle_sets_7d: Record<string, number>;
  prs: { exercise: string; e1rm: number; weight_kg: number; reps: number; date: string }[];
  exercise_history: Record<string, { date: string; e1rm: number }[]>;
}

export interface Brief {
  content: { headline: string; status: string; recommendation: string; focus: string[] };
  model: string;
  created_at: number;
}

export interface Settings {
  ai_model: string | null;
  ai_zdr: boolean;
  ai_only_mistral: boolean;
  ai_consent: boolean;
  ai_consent_at: number | null;
  /** Null: never asked (consent from before there was a training plan). */
  ai_share_plan: boolean | null;
  retention_days: number;
  theme: "dark" | "light" | "system";
  sync_minutes: 5 | 15 | 30 | 60;
  version: string;
  demo: boolean;
}

export interface AiModel {
  id: string;
  name: string;
  created: number;
  context_length: number | null;
  price_in: number;
  price_out: number;
}

export interface SyncStatus {
  running: boolean;
  kind: "full" | "live";
  phase: string;
  progress: number;
  message: string;
  finished_at: number | null;
  errors: Record<string, string>;
}
