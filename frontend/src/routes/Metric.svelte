<script lang="ts">
  import ErrorCard from "../lib/components/ErrorCard.svelte";
  import { ApiError, get } from "../lib/api";
  import { app } from "../lib/app.svelte";
  import { avg, clockTime, dayParam, duration, hm, longDate, n, zoneColor, textColor } from "../lib/format";
  import { HRV_STATUS, ZONE_LABEL, labelOf } from "../lib/labels";
  import { router } from "../lib/router.svelte";
  import type { DayView, Trends } from "../lib/types";
  import BackHead from "../lib/components/BackHead.svelte";
  import Chart from "../lib/components/Chart.svelte";
  import CourseChart from "../lib/components/CourseChart.svelte";
  import DayNav from "../lib/components/DayNav.svelte";
  import Events from "../lib/components/Events.svelte";
  import Segmented from "../lib/components/Segmented.svelte";
  import StackBar from "../lib/components/StackBar.svelte";
  import StepBars from "../lib/components/StepBars.svelte";

  type Key = "heart" | "battery" | "sleep" | "hrv" | "steps" | "recovery";
  type Series = { key: string; title: string; unit: string; color: string; bar?: boolean; digits?: number; zero?: boolean };
  const METRICS: Record<Key, { title: string; icon: string; color: string; trends: Series[] }> = {
    heart: { title: "Herzfrequenz", icon: "heart", color: "var(--c-heart)", trends: [{ key: "resting_hr", title: "Ruhepuls", unit: "bpm", color: "var(--c-heart)" }] },
    battery: {
      title: "Body Battery",
      icon: "battery",
      color: "var(--c-battery)",
      trends: [
        { key: "body_battery", title: "Höchststand", unit: "", color: "var(--c-battery)", zero: true },
        { key: "stress", title: "Stress Ø", unit: "", color: "var(--c-stress)", zero: true },
      ],
    },
    sleep: {
      title: "Schlaf",
      icon: "sleep",
      color: "var(--c-sleep)",
      trends: [
        { key: "sleep_h", title: "Schlafdauer", unit: "h", color: "var(--c-sleep)", bar: true, digits: 1, zero: true },
        { key: "sleep_score", title: "Schlafscore", unit: "", color: "var(--c-sleep)", zero: true },
      ],
    },
    hrv: { title: "HRV", icon: "hrv", color: "var(--c-hrv)", trends: [{ key: "hrv", title: "HRV in der Nacht", unit: "ms", color: "var(--c-hrv)" }] },
    steps: { title: "Schritte", icon: "steps", color: "var(--c-activity)", trends: [{ key: "steps", title: "Schritte pro Tag", unit: "", color: "var(--c-activity)", bar: true, zero: true }] },
    recovery: { title: "Erholung", icon: "today", color: "var(--c-good)", trends: [{ key: "recovery", title: "Erholung", unit: "", color: "var(--c-good)", zero: true }] },
  };

  const key = $derived.by((): Key => {
    const m = router.query.get("m") ?? "";
    return Object.hasOwn(METRICS, m) ? (m as Key) : "heart";
  });
  const meta = $derived(METRICS[key]);
  const day = $derived(dayParam(router.query, app.today));

  const RANGES = [7, 30, 365];
  /** 0 = the day itself; part of the address, so reload and back keep it. */
  const range = $derived(RANGES.find((r) => String(r) === router.query.get("r")) ?? 0);
  function setRange(r: number) {
    const q = new URLSearchParams(router.query);
    if (r) q.set("r", String(r));
    else q.delete("r");
    router.go(`/metric?${q}`, true);
  }
  let data = $state<DayView | null>(null);
  let trends = $state<{ range: number; data: Trends } | null>(null);
  let error = $state<string | null>(null);

  $effect(() => {
    void app.dataVersion;
    const [d, r] = [day, range];
    const current = () => d === day && r === range;
    const load = r ? get<Trends>(`/api/trends?days=${r}`).then((t) => void (current() && (trends = { range: r, data: t }))) : get<DayView>(`/api/day/${d}`).then((v) => void (current() && (data = v)));
    load.then(
      () => void (current() && (error = null)),
      (e) => void (current() && (error = e instanceof ApiError ? e.message : "Daten konnten nicht geladen werden.")),
    );
  });

  const s = $derived(data?.summary);
  const night = $derived.by(() => {
    const hrv = data?.course.hrv ?? [];
    return hrv.length ? { from: Math.floor(hrv[0][0] / 60) * 60, to: Math.max(Math.ceil((hrv.at(-1)?.[0] ?? 0) / 60) * 60, Math.floor(hrv[0][0] / 60) * 60 + 60) } : { from: 0, to: 480 };
  });
  const baseline = $derived<[number, number] | null>(data?.hrv?.baseline_low && data.hrv.baseline_high ? [data.hrv.baseline_low, data.hrv.baseline_high] : null);
  const stages = $derived(
    data?.sleep?.total_s
      ? [
          { name: "Tief", seconds: data.sleep.deep_s ?? 0, color: "#4b48d6" },
          { name: "Leicht", seconds: data.sleep.light_s ?? 0, color: "#7d7aff" },
          { name: "REM", seconds: data.sleep.rem_s ?? 0, color: "#5ac8fa" },
          { name: "Wach", seconds: data.sleep.awake_s ?? 0, color: "#ff9f0a" },
        ]
      : [],
  );
  const stress = $derived(
    s?.stress_rest_s !== undefined || s?.stress_low_s !== undefined
      ? [
          { name: "Ruhe", seconds: s?.stress_rest_s ?? 0, color: "var(--c-hrv)" },
          { name: "Niedrig", seconds: s?.stress_low_s ?? 0, color: "color-mix(in srgb, var(--c-stress) 45%, var(--card))" },
          { name: "Mittel", seconds: s?.stress_medium_s ?? 0, color: "color-mix(in srgb, var(--c-stress) 72%, var(--card))" },
          { name: "Hoch", seconds: s?.stress_high_s ?? 0, color: "var(--c-stress)" },
        ]
      : [],
  );
  const zoneMax = $derived(Math.max(1, ...(data?.zones?.minutes ?? [])));
  const restNote = $derived.by(() => {
    if (!s?.resting_hr || !data?.resting_hr_week) return null;
    const d = Math.round(s.resting_hr - data.resting_hr_week);
    if (d === 0) return "Dein Ruhepuls liegt genau in deinem Schnitt der letzten 7 Tage.";
    return `Dein Ruhepuls liegt ${Math.abs(d)} ${Math.abs(d) === 1 ? "Schlag" : "Schläge"} ${d < 0 ? "unter" : "über"} deinem Schnitt der letzten 7 Tage.${d >= 5 ? " Das kann auf wenig Erholung, Alkohol oder einen Infekt hindeuten." : ""}`;
  });
  // The course has gaps between readings; the daily figures know the real extremes.
  const known = (v: (number | null | undefined)[]) => v.filter((x): x is number => typeof x === "number");
  const least = (...v: (number | null | undefined)[]) => (known(v).length ? Math.min(...known(v)) : null);
  const most = (...v: (number | null | undefined)[]) => (known(v).length ? Math.max(...known(v)) : null);
  const COMP = { hrv: "HRV", rhr: "Ruhepuls", sleep: "Schlaf" } as const;
</script>

{#snippet stat(label: string, value: string, unit = "")}
  <div class="stat"><p class="eyebrow">{label}</p><p class="value num">{value}{#if unit && value !== "–"}<small>{unit}</small>{/if}</p></div>
{/snippet}

<div class="page narrow">
  <BackHead title={meta.title} sub={range ? `Letzte ${range === 365 ? "12 Monate" : `${range} Tage`}` : `${key === "sleep" || key === "hrv" ? "Nacht auf " : ""}${longDate(new Date(`${day}T12:00:00`))}`} icon={meta.icon} color={meta.color} href={router.query.has("day") ? `/day?day=${day}` : "/"} />
  <div class="seg-wrap">
    <Segmented label="Zeitraum" bind:value={() => range, setRange} options={[{ value: 0, label: key === "sleep" || key === "hrv" ? "Nacht" : "Tag" }, { value: 7, label: "7 T" }, { value: 30, label: "30 T" }, { value: 365, label: "1 J" }]} />
  </div>

  {#if error && (range ? trends?.range !== range : data?.date !== day)}
    <ErrorCard message={error} />
  {:else if range}
    {#if trends?.range !== range}
      <div class="skeleton sk"></div>
    {:else}
      {#each meta.trends as t (t.key)}
        {const values = $derived((trends.data[t.key] ?? []) as (number | null)[])}
        <section class="card">
          <div class="head"><h2 class="title grow">{t.title}</h2><span class="small muted num">Ø {n(avg(values), t.digits ?? 0)} {t.unit}</span></div>
          <Chart {values} labels={trends.data.days} color={t.color} kind={t.bar ? "bar" : "line"} unit={t.unit} digits={t.digits ?? 0} zeroBased={t.zero ?? false} height={210} />
        </section>
      {/each}
    {/if}
  {:else}
    <DayNav {day} />
    {#if !data || data.date !== day}
      <div class="skeleton sk"></div>
    {:else if key === "heart"}
      <section class="card">
        <p class="big num">{data.hr_stats ? data.hr_stats.latest[1] : "–"}<small>bpm{data.hr_stats ? ` um ${clockTime(data.hr_stats.latest[0])}` : ""}</small></p>
        <CourseChart points={data.course.hr} bands={data.bands} color="var(--c-heart)" unit="bpm" ticks={5} label="Herzfrequenz über den Tag" height={230} />
      </section>
      <div class="stats">
        {@render stat("Ruhepuls", n(s?.resting_hr), "bpm")}
        {@render stat("Ø 7 Tage Ruhe", n(data.resting_hr_week), "bpm")}
        {@render stat("Niedrigster", n(least(data.hr_stats?.min, s?.min_hr)), "bpm")}
        {@render stat("Höchster", n(most(data.hr_stats?.max, s?.max_hr)), "bpm")}
      </div>
      {#if data.zones}
        <section class="card">
          <h2 class="title">Zeit in Zonen</h2>
          <ul class="zones">
            {#each [5, 4, 3, 2, 1] as z (z)}
              {const minutes = $derived(data.zones.minutes[z - 1])}
              <li><span class="muted">Zone {z}</span><span class="track"><span style:width={`${(minutes / zoneMax) * 100}%`} style:opacity={0.28 + z * 0.144}></span></span><span class="num">{duration(minutes * 60) === "–" ? "0 min" : duration(minutes * 60)}</span></li>
            {/each}
          </ul>
          <p class="tiny faint">Ab 50 % deiner maximalen Herzfrequenz von {n(data.zones.max_hr)} bpm, in Schritten von 10 %.</p>
        </section>
      {/if}
      {#if restNote}<section class="card"><p class="eyebrow">Einordnung</p><p class="small muted note">{restNote}</p></section>{/if}
    {:else if key === "battery"}
      <section class="card">
        <p class="big num">{data.course.bb.at(-1)?.[1] ?? n(s?.body_battery_latest)}<small>/ 100</small></p>
        <CourseChart points={data.course.bb} bands={data.bands} color="var(--c-battery)" lo={0} hi={100} ticks={4} maxGap={180} label="Body Battery über den Tag" height={200} />
      </section>
      <div class="stats">
        {@render stat("Geladen", s?.body_battery_charged !== undefined ? `+${s.body_battery_charged}` : "–")}
        {@render stat("Verbraucht", s?.body_battery_drained !== undefined ? `−${s.body_battery_drained}` : "–")}
        {@render stat("Höchster", n(s?.body_battery_high))}
        {@render stat("Tiefster", n(s?.body_battery_low))}
      </div>
      <section class="card"><h2 class="title">Was deine Energie bewegt hat</h2><Events events={data.events} bands={data.bands} /></section>
      <section class="card">
        <div class="head"><h2 class="title grow">Stress</h2><span class="small muted num">Ø {n(s?.stress_avg)}</span></div>
        {#if stress.length}<StackBar parts={stress} label="Stress nach Stufen" />{/if}
        <p class="tiny faint">Garmin liefert Stress nur als Anteile, nicht als Verlauf.</p>
      </section>
    {:else if key === "sleep"}
      <section class="card">
        <div class="head">
          <p class="big num grow">{#if hm(data.sleep?.total_s)}{hm(data.sleep?.total_s)?.h}<small>h</small> {hm(data.sleep?.total_s)?.m}<small>min</small>{:else}–{/if}</p>
          {#if data.sleep?.score}<span class="pill num">Score {data.sleep.score}</span>{/if}
        </div>
        <p class="small muted num sub">{data.sleep?.start && data.sleep.end ? `${data.sleep.start.slice(11, 16)} – ${data.sleep.end.slice(11, 16)} · ` : ""}Ziel {n(data.sleep_goal_h, data.sleep_goal_h % 1 ? 1 : 0)} h</p>
        {#if stages.length}<StackBar parts={stages} label="Schlafphasen" />{:else}<p class="muted small">Für diese Nacht ist noch kein Schlaf erfasst.</p>{/if}
      </section>
      <section class="card">
        <div class="head"><h2 class="title grow">HRV in der Nacht</h2>{#if data.hrv?.last_night}<span class="small muted num">Ø {data.hrv.last_night} ms</span>{/if}</div>
        <CourseChart points={data.course.hrv} from={night.from} to={night.to} range={baseline} color="var(--c-hrv)" unit="ms" label="HRV in der Nacht" height={150} />
        {#if baseline}<p class="tiny faint">Grauer Bereich: deine Baseline {baseline[0]}–{baseline[1]} ms</p>{/if}
      </section>
      <div class="stats">
        {@render stat("Atmung", n(data.sleep?.respiration_avg ?? s?.respiration_avg, 1), "/min")}
        {@render stat("SpO₂ nachts", n(data.sleep?.spo2_avg ?? s?.spo2_avg), "%")}
        {@render stat("Schlafpuls", n(data.sleep?.avg_hr), "bpm")}
        {@render stat("Aufgewacht", n(data.sleep?.awakenings), "×")}
      </div>
    {:else if key === "hrv"}
      <section class="card">
        <div class="head"><p class="big num grow">{n(data.hrv?.last_night)}{#if data.hrv?.last_night}<small>ms Ø</small>{/if}</p>{#if data.hrv?.status}<span class="pill">{labelOf(HRV_STATUS, data.hrv.status)}</span>{/if}</div>
        <CourseChart points={data.course.hrv} from={night.from} to={night.to} range={baseline} color="var(--c-hrv)" unit="ms" label="HRV in der Nacht" height={220} />
        {#if baseline}<p class="tiny faint">Grauer Bereich: deine Baseline {baseline[0]}–{baseline[1]} ms</p>{/if}
      </section>
      <div class="stats">{@render stat("Ø 7 Tage", n(data.hrv?.weekly_avg), "ms")}{@render stat("Ruhepuls", n(s?.resting_hr), "bpm")}</div>
    {:else if key === "steps"}
      <section class="card">
        <p class="big num">{n(s?.steps)}{#if s?.step_goal}<small>/ {n(s.step_goal)}</small>{/if}</p>
        <StepBars hours={data.course.steps_hourly} height={200} />
        <p class="tiny faint">Garmin liefert nur die Tagessumme. Die Stunden berechnet Forma aus den Synchronisationen, sie sind also ungefähr.</p>
      </section>
      <div class="stats">
        {@render stat("Strecke", s?.distance_m ? n(s.distance_m / 1000, 1) : "–", "km")}
        {@render stat("Stockwerke", n(s?.floors))}
        {@render stat("Aktiv", n(s?.calories_active), "kcal")}
        {@render stat("Gesamt", n(s?.calories_total), "kcal")}
      </div>
    {:else}
      <section class="card">
        {#if data.recovery}
          <p class="big num">{data.recovery.score}<small>/ 100</small> <span class="zone" style:color={textColor(zoneColor(data.recovery.zone))}>{ZONE_LABEL[data.recovery.zone]}</span></p>
          <ul class="zones comps">
            {#each ["hrv", "rhr", "sleep"] as const as c (c)}
              {const v = $derived(data.recovery.components[c])}
              <li><span class="muted">{COMP[c]}</span><span class="track"><span style:width={`${v ?? 0}%`} style:background={c === "hrv" ? "var(--c-hrv)" : c === "rhr" ? "var(--c-heart)" : "var(--c-sleep)"}></span></span><span class="num">{v ?? "–"}</span></li>
            {/each}
          </ul>
        {:else}<p class="muted small">Für die Erholung fehlen Schlaf-, HRV- oder Ruhepulsdaten dieser Nacht.</p>{/if}
        <p class="tiny faint">HRV und Ruhepuls im Vergleich zu deinen letzten 30 Tagen, dazu Dauer und Qualität des Schlafs.</p>
      </section>
      <div class="stats">
        {@render stat("HRV", n(data.hrv?.last_night), "ms")}
        {@render stat("Ruhepuls", n(s?.resting_hr), "bpm")}
        {@render stat("Schlaf", data.sleep?.total_s ? duration(data.sleep.total_s) : "–")}
        {@render stat("Schlafscore", n(data.sleep?.score))}
      </div>
    {/if}
  {/if}
</div>

<style>
  .narrow {
    max-width: 820px;
    display: flex;
    flex-direction: column;
    gap: var(--s-4);
  }
  .narrow :global(.back-head) {
    margin-bottom: 0;
  }
  .seg-wrap :global(.seg) {
    display: flex;
  }
  .seg-wrap :global(.seg button) {
    flex: 1;
    height: 40px;
  }
  .sk {
    height: 280px;
  }
  .head {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 8px;
  }
  .big {
    font-size: 34px;
    font-weight: 700;
    letter-spacing: -0.035em;
    line-height: 1.15;
    margin-bottom: 6px;
  }
  .big small,
  .value small {
    margin: 0 3px 0 4px;
    font-size: 13px;
    font-weight: 500;
    letter-spacing: 0;
    color: var(--text-3);
  }
  .sub {
    margin: -4px 0 14px;
  }
  .zone {
    margin-left: 6px;
    font-size: 15px;
    letter-spacing: 0;
  }
  .stats {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
    gap: var(--s-3);
  }
  .stat {
    padding: 13px 16px;
    border-radius: var(--r-lg);
    border: 1px solid var(--line);
    background: var(--card);
  }
  .value {
    margin-top: 2px;
    font-size: 23px;
    font-weight: 650;
    letter-spacing: -0.03em;
  }
  .note {
    margin-top: 6px;
  }
  .zones {
    list-style: none;
    margin: 12px 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 11px;
    font-size: 14px;
  }
  .zones li {
    display: grid;
    grid-template-columns: 56px 1fr 84px;
    align-items: center;
    gap: 12px;
  }
  .zones.comps li {
    grid-template-columns: 72px 1fr 32px;
  }
  .zones .num {
    text-align: right;
    font-weight: 600;
  }
  .track {
    height: 8px;
    border-radius: 4px;
    background: var(--fill);
    overflow: hidden;
  }
  .track span {
    display: block;
    height: 100%;
    border-radius: 4px;
    background: var(--c-heart);
  }
  @media (max-width: 640px) {
    .stats {
      grid-template-columns: 1fr 1fr;
    }
  }
</style>
