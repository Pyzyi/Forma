<script lang="ts">
  import ErrorCard from "../lib/components/ErrorCard.svelte";
  import { ApiError, get } from "../lib/api";
  import { app } from "../lib/app.svelte";
  import { avg, last, n } from "../lib/format";
  import type { Trends } from "../lib/types";
  import { router } from "../lib/router.svelte";
  import Chart from "../lib/components/Chart.svelte";
  import Insights from "../lib/components/Insights.svelte";
  import Segmented from "../lib/components/Segmented.svelte";

  type Metric = {
    key: string;
    title: string;
    unit: string;
    color: string;
    kind?: "line" | "bar";
    digits?: number;
    zeroBased?: boolean;
    /** true = lower values are better (shown in delta colouring). */
    lowerBetter?: boolean;
    /** Neither more nor less is better as such. */
    neutral?: boolean;
    sum?: boolean;
  };

  const METRICS: Metric[] = [
    { key: "recovery", title: "Erholung", unit: "", color: "var(--c-good)", zeroBased: true },
    { key: "hrv", title: "HRV (Nacht)", unit: "ms", color: "var(--c-hrv)" },
    { key: "resting_hr", title: "Ruhepuls", unit: "bpm", color: "var(--c-heart)", lowerBetter: true },
    { key: "sleep_h", title: "Schlafdauer", unit: "h", color: "var(--c-sleep)", kind: "bar", digits: 1, zeroBased: true },
    { key: "load", title: "Trainingsbelastung", unit: "", color: "var(--c-load)", kind: "bar", zeroBased: true, sum: true },
    { key: "steps", title: "Schritte", unit: "", color: "var(--c-activity)", kind: "bar", zeroBased: true },
    { key: "calories_eaten", title: "Gegessen", unit: "kcal", color: "var(--c-activity)", kind: "bar", zeroBased: true, neutral: true },
    { key: "weight", title: "Gewicht", unit: "kg", neutral: true, color: "var(--text-2)", digits: 1 },
    { key: "vo2max", title: "VO2max", unit: "", color: "var(--c-hrv)" },
    { key: "stress", title: "Stress", unit: "", color: "var(--c-stress)", lowerBetter: true, zeroBased: true },
    { key: "body_battery", title: "Body Battery (Hoch)", unit: "", color: "var(--c-battery)", zeroBased: true },
  ];

  type Tab = "history" | "insights";
  const tab = $derived<Tab>(router.query.get("tab") === "insights" ? "insights" : "history");
  const show = (t: Tab) => router.go(t === "insights" ? "/trends?tab=insights" : "/trends", true);

  let range = $state(30);
  let data = $state<Trends | null>(null);
  let error = $state<string | null>(null);

  let shown = 0;
  $effect(() => {
    void app.dataVersion;
    const days = range;
    if (tab !== "history") return;
    if (days !== shown) data = null; // a background refresh keeps the charts visible
    shown = days;
    get<Trends>(`/api/trends?days=${days}`)
      .then((d) => {
        if (days !== range) return;
        data = d;
        error = null;
      })
      .catch((e) => days === range && (error = e instanceof ApiError ? e.message : "Trends konnten nicht geladen werden."));
  });

  function series(key: string): (number | null)[] {
    return (data?.[key] as (number | null)[] | undefined) ?? [];
  }

  function stats(m: Metric) {
    const v = series(m.key);
    const half = Math.floor(v.length / 2);
    const recent = avg(v.slice(half));
    const earlier = avg(v.slice(0, half));
    const total = m.sum ? v.reduce<number>((a, b) => a + (b ?? 0), 0) : null;
    const change = recent !== null && earlier !== null && earlier !== 0 ? ((recent - earlier) / Math.abs(earlier)) * 100 : null;
    return { mean: avg(v), latest: last(v), total, change, has: v.some((x) => x !== null) };
  }

  const visible = $derived(data ? METRICS.filter((m) => stats(m).has) : []);
  const hidden = $derived(data ? METRICS.filter((m) => !stats(m).has) : []);
</script>

<div class="page">
  <header class="page-head">
    <div>
      <p class="eyebrow">{tab === "insights" ? "Was miteinander einhergeht" : "Verlauf"}</p>
      <h1 class="title-xl">Trends</h1>
    </div>
    <Segmented
      label="Ansicht"
      bind:value={() => tab, show}
      options={[
        { value: "history", label: "Verlauf" },
        { value: "insights", label: "Zusammenhänge" },
      ]}
    />
  </header>

  {#if tab === "insights"}
    <Insights />
  {:else}
  <div class="range">
    <Segmented
      label="Zeitraum"
      bind:value={range}
      options={[
        { value: 7, label: "7 T" },
        { value: 30, label: "30 T" },
        { value: 90, label: "90 T" },
        { value: 365, label: "1 J" },
      ]}
    />
  </div>

  {#if error}<ErrorCard message={error} />{/if}
  {#if !data}
    {#if !error}
    <div class="grid charts">{#each [0, 1, 2, 3] as i (i)}<div class="skeleton sk"></div>{/each}</div>{/if}
  {:else if !visible.length}
    <div class="card empty"><p class="muted">Für diesen Zeitraum liegen noch keine Daten vor.</p></div>
  {:else}
    <div class="grid charts">
      {#each visible as m (m.key)}
        {const s = $derived(stats(m))}
        <section class="card chart-card">
          <div class="head">
            <div>
              <p class="eyebrow">{m.title}</p>
              <p class="value num">
                {m.sum ? n(s.total) : n(s.mean, m.digits ?? 0)}<small>{m.unit}</small>
                <span class="label">{m.sum ? "gesamt" : "Ø"}</span>
              </p>
            </div>
            {#if s.change !== null && Math.abs(s.change) >= 0.5}
              {const good = $derived(m.lowerBetter ? s.change < 0 : s.change > 0)}
              <span class={["trend", { good: good && !m.neutral, bad: !good && !m.neutral }]} title="Zweite Hälfte des Zeitraums gegenüber der ersten">
                {s.change > 0 ? "▲" : "▼"} {n(Math.abs(s.change), 1)} %
              </span>
            {/if}
          </div>
          <Chart
            values={series(m.key)}
            labels={data.days}
            color={m.color}
            kind={m.kind ?? "line"}
            unit={m.unit}
            digits={m.digits ?? 0}
            zeroBased={m.zeroBased ?? false}
            height={180}
          />
        </section>
      {/each}
    </div>
    {#if hidden.length}
      <p class="tiny faint hint">Keine Daten im Zeitraum: {hidden.map((m) => m.title).join(", ")}.</p>
    {/if}
  {/if}
  {/if}
</div>

<style>
  .range {
    margin-bottom: var(--s-4);
  }
  .charts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .sk {
    height: 270px;
  }
  .chart-card {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .head {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
  }
  .value {
    margin-top: 4px;
    font-size: 26px;
    font-weight: 650;
    letter-spacing: -0.03em;
    display: flex;
    align-items: baseline;
    gap: 3px;
  }
  .value small {
    font-size: 13px;
    color: var(--text-3);
    font-weight: 550;
    letter-spacing: 0;
  }
  .value .label {
    margin-left: 6px;
    font-size: 12px;
    color: var(--text-3);
    font-weight: 500;
    letter-spacing: 0;
  }
  .trend {
    font-size: 12px;
    font-weight: 600;
    padding: 4px 9px;
    border-radius: 999px;
    background: var(--fill);
    white-space: nowrap;
  }
  .trend.good {
    color: var(--good-text);
  }
  .trend.bad {
    color: var(--fair-text);
  }
  .empty {
    padding: 48px;
    text-align: center;
  }
  .hint {
    margin-top: var(--s-4);
  }
  @media (max-width: 960px) {
    .charts {
      grid-template-columns: 1fr;
    }
  }
  @media (max-width: 480px) {
    .page-head {
      flex-direction: column;
      align-items: flex-start;
    }
  }
</style>
