<script lang="ts">
  import ErrorCard from "../lib/components/ErrorCard.svelte";
  import { ApiError, get } from "../lib/api";
  import { app } from "../lib/app.svelte";
  import { duration, n, shortDate } from "../lib/format";
  import { MUSCLES, labelOf } from "../lib/labels";
  import { router } from "../lib/router.svelte";
  import type { Session, Strength } from "../lib/types";
  import Chart from "../lib/components/Chart.svelte";
  import PlanTab from "../lib/components/PlanTab.svelte";
  import Segmented from "../lib/components/Segmented.svelte";
  import SessionDetail from "../lib/components/SessionDetail.svelte";
  import SessionRow from "../lib/components/SessionRow.svelte";
  import Sparkline from "../lib/components/Sparkline.svelte";

  // The view is part of the address, so links and reloads lead back to it.
  const TABS = ["sessions", "strength", "plan"] as const;
  type Tab = (typeof TABS)[number];
  const tab = $derived<Tab>(TABS.find((t) => t === router.query.get("tab")) ?? "sessions");
  const show = (t: Tab) => router.go(t === "sessions" ? "/training" : `/training?tab=${t}`, true);
  let range = $state(30);
  let filter = $state<"all" | "strength" | "cardio">("all");
  let sessions = $state<Session[] | null>(null);
  let strength = $state<Strength | null>(null);
  let error = $state<string | null>(null);
  let selected = $state<string | null>(null);

  const fail = (e: unknown) => (error = e instanceof ApiError ? e.message : "Daten konnten nicht geladen werden.");

  // A sequence number per request: only the newest answer is applied, so a slow
  // response for an old range cannot overwrite the current one.
  let seq = 0;

  let loaded = 0;
  $effect(() => {
    void app.dataVersion;
    const days = range;
    const id = ++seq;
    if (range !== loaded) sessions = null; // a background refresh keeps the list
    loaded = range;
    error = null;
    get<{ sessions: Session[] }>(`/api/training/sessions?days=${days}`)
      .then((r) => {
        if (id === seq) sessions = [...r.sessions].sort((a, b) => b.start_ts - a.start_ts);
      })
      .catch((e) => id === seq && fail(e));
  });

  $effect(() => {
    void app.dataVersion;
    if (tab !== "strength") return;
    error = null;
    get<Strength>("/api/training/strength?weeks=12").then((r) => (strength = r), fail);
  });

  const shown = $derived((sessions ?? []).filter((s) => filter === "all" || s.kind === filter));

  /** Group sessions by ISO-like week start (Monday) for section headers. */
  const groups = $derived.by(() => {
    const out: { label: string; items: Session[] }[] = [];
    for (const s of shown) {
      const d = new Date(s.start_ts * 1000);
      const monday = new Date(d.getFullYear(), d.getMonth(), d.getDate() - ((d.getDay() + 6) % 7));
      const label = `Woche ab ${monday.toLocaleDateString("de-DE", { day: "numeric", month: "long" })}`;
      const g = out.at(-1);
      if (g && g.label === label) g.items.push(s);
      else out.push({ label, items: [s] });
    }
    return out;
  });

  const totals = $derived.by(() => {
    const list = sessions ?? [];
    return {
      count: list.length,
      strength: list.filter((s) => s.kind === "strength").length,
      time: list.reduce((a, s) => a + (s.duration_s ?? 0), 0),
      tonnage: list.reduce((a, s) => a + (s.tonnage_kg ?? 0), 0),
      distance: list.reduce((a, s) => a + (s.distance_m ?? 0), 0),
    };
  });

  const muscleRows = $derived.by(() => {
    if (!strength) return [];
    const entries = Object.entries(strength.muscle_sets_7d).filter(([, v]) => v > 0);
    const max = Math.max(20, ...entries.map(([, v]) => v));
    return entries.map(([k, v]) => ({ key: k, label: labelOf(MUSCLES, k), sets: v, pct: (v / max) * 100, zone: v < 10 ? "low" : v <= 20 ? "ok" : "high" }));
  });
  const muscleScale = $derived(Math.max(20, ...muscleRows.map((r) => r.sets)));
</script>

<div class="page">
  <header class="page-head">
    <div>
      <p class="eyebrow">Garmin & Hevy</p>
      <h1 class="title-xl">Training</h1>
    </div>
    <Segmented
      label="Ansicht"
      bind:value={() => tab, show}
      options={[
        { value: "sessions", label: "Einheiten" },
        { value: "strength", label: "Kraft" },
        { value: "plan", label: "Plan" },
      ]}
    />
  </header>

  {#if error && tab !== "plan"}
    <ErrorCard message={error} />
  {/if}

  {#if tab === "sessions"}
    <div class="grid kpis">
      <div class="card kpi"><span class="eyebrow">Einheiten</span><span class="num big">{sessions ? totals.count : "–"}</span><span class="tiny faint">davon {totals.strength} Kraft</span></div>
      <div class="card kpi"><span class="eyebrow">Trainingszeit</span><span class="num big">{sessions ? duration(totals.time) : "–"}</span><span class="tiny faint">in {range} Tagen</span></div>
      <div class="card kpi"><span class="eyebrow">Volumen</span><span class="num big">{sessions ? n(totals.tonnage / 1000, 1) : "–"}<small>t</small></span><span class="tiny faint">bewegte Last (Hevy)</span></div>
      <div class="card kpi"><span class="eyebrow">Distanz</span><span class="num big">{sessions ? n(totals.distance / 1000, 1) : "–"}<small>km</small></span><span class="tiny faint">Ausdauer (Garmin)</span></div>
    </div>

    <section class="card list">
      <div class="toolbar">
        <Segmented
          label="Filter"
          bind:value={filter}
          options={[
            { value: "all", label: "Alle" },
            { value: "strength", label: "Kraft" },
            { value: "cardio", label: "Ausdauer" },
          ]}
        />
        <Segmented
          label="Zeitraum"
          bind:value={range}
          options={[
            { value: 30, label: "30 T" },
            { value: 90, label: "90 T" },
            { value: 365, label: "1 J" },
          ]}
        />
      </div>
      {#if !sessions}
        {#each [0, 1, 2, 3] as i (i)}<div class="skeleton sk-row"></div>{/each}
      {:else if !groups.length}
        <p class="muted small empty">Keine Einheiten in diesem Zeitraum.</p>
      {:else}
        {#each groups as g (g.label)}
          <h3 class="week">{g.label}<span class="faint"> · {g.items.length}</span></h3>
          {#each g.items as s (s.id)}<SessionRow {s} onclick={() => (selected = s.id)} />{/each}
        {/each}
      {/if}
    </section>
  {:else if tab === "plan"}
    <PlanTab />
  {:else if !strength}
    <div class="grid two">{#each [0, 1, 2, 3] as i (i)}<div class="skeleton sk-card"></div>{/each}</div>
  {:else}
    <div class="grid two">
      <section class="card">
        <div class="card-head"><span class="title">Wochenvolumen</span><span class="tiny faint">kg · 12 Wochen</span></div>
        <Chart values={strength.tonnage} labels={strength.weeks} kind="bar" color="var(--c-activity)" unit="kg" zeroBased labelFormat={shortDate} height={200} />
      </section>
      <section class="card">
        <div class="card-head"><span class="title">Krafteinheiten pro Woche</span></div>
        <Chart values={strength.sessions} labels={strength.weeks} kind="bar" color="var(--c-load)" zeroBased labelFormat={shortDate} height={200} />
      </section>

      <section class="card">
        <div class="card-head">
          <span class="title">Harte Sätze pro Muskel</span>
          <span class="tiny faint">letzte 7 Tage</span>
        </div>
        {#if muscleRows.length}
          <div class="muscles">
            {#each muscleRows as r (r.key)}
              <div class="mrow">
                <span class="mlabel">{r.label}</span>
                <span class="mtrack"
                  ><span class="band" style:left={`${(10 / muscleScale) * 100}%`} style:width={`${(10 / muscleScale) * 100}%`}></span><span
                    class="mfill {r.zone}"
                    style:width={`${r.pct}%`}
                  ></span></span
                >
                <span class="num mval">{n(r.sets, r.sets % 1 ? 1 : 0)}</span>
              </div>
            {/each}
          </div>
          <p class="tiny faint">Schattierter Bereich: 10–20 Sätze pro Woche, ein gängiger Richtwert für Muskelaufbau. Sekundär beteiligte Muskeln zählen halb.</p>
        {:else}
          <p class="muted small">Keine Krafteinheiten in den letzten 7 Tagen.</p>
        {/if}
      </section>

      <section class="card">
        <div class="card-head"><span class="title">Bestleistungen</span><span class="tiny faint">geschätztes 1RM · 12 Wochen</span></div>
        {#if strength.prs.length}
          <table class="prs">
            <thead><tr><th>Übung</th><th class="r">e1RM</th><th class="r">Satz</th><th class="r">Datum</th></tr></thead>
            <tbody>
              {#each strength.prs as p (p.exercise)}
                <tr>
                  <td>{p.exercise}</td>
                  <td class="r num strong">{n(p.e1rm, 1)} kg</td>
                  <td class="r num muted">{n(p.weight_kg, 1)} × {p.reps}</td>
                  <td class="r muted">{shortDate(p.date)}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        {:else}
          <p class="muted small">Noch keine Sätze mit Gewicht und bis zu 12 Wiederholungen erfasst.</p>
        {/if}
      </section>
    </div>

    {#if Object.keys(strength.exercise_history).length}
      <h2 class="section-title">Kraftentwicklung</h2>
      <div class="grid four">
        {#each Object.entries(strength.exercise_history) as [title, hist] (title)}
          {const first = $derived(hist[0]?.e1rm)}
          {const latest = $derived(hist.at(-1)?.e1rm)}
          <section class="card ex">
            <p class="eyebrow ex-title" {title}>{title}</p>
            <p class="num ex-val">{n(latest, 1)}<small>kg</small></p>
            {#if first && latest && hist.length > 1}
              <p class={["tiny", { up: latest > first, down: latest < first }]}>{latest > first ? "+" : latest < first ? "−" : "±"}{n(Math.abs(latest - first), 1)} kg seit {shortDate(hist[0].date)}</p>
            {/if}
            <Sparkline values={hist.map((h) => h.e1rm)} color="var(--c-activity)" height={48} />
          </section>
        {/each}
      </div>
    {/if}
  {/if}
</div>

<SessionDetail bind:id={selected} />

<style>
  .kpis {
    grid-template-columns: repeat(4, minmax(0, 1fr));
    margin-bottom: var(--s-4);
  }
  .kpi {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .big {
    font-size: 26px;
    font-weight: 650;
    letter-spacing: -0.03em;
  }
  .big small {
    margin-left: 3px;
    font-size: 14px;
    color: var(--text-3);
    letter-spacing: 0;
  }
  .list {
    padding-bottom: 10px;
  }
  .toolbar {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: 8px;
  }
  .week {
    font-size: 12px;
    font-weight: 600;
    color: var(--text-2);
    text-transform: uppercase;
    letter-spacing: 0.06em;
    margin: 20px 0 4px;
  }
  .sk-row {
    height: 58px;
    margin-top: 10px;
  }
  .sk-card {
    height: 280px;
  }
  .empty {
    padding: 32px 0;
    text-align: center;
  }
  .two {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .four {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
  .section-title {
    font-size: 17px;
    font-weight: 650;
    margin: 28px 0 12px;
  }
  .muscles {
    position: relative;
    display: flex;
    flex-direction: column;
    gap: 9px;
    margin-bottom: 12px;
  }
  .band {
    position: absolute;
    top: 0;
    bottom: 0;
    background: color-mix(in srgb, var(--c-good) 14%, transparent);
  }
  .mrow {
    position: relative;
    display: grid;
    grid-template-columns: 110px 1fr 34px;
    align-items: center;
    gap: 12px;
    font-size: 13px;
  }
  .mlabel {
    color: var(--text-2);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .mtrack {
    position: relative;
    height: 8px;
    border-radius: 4px;
    background: var(--fill);
    overflow: hidden;
  }
  .mfill {
    position: relative;
    display: block;
    height: 100%;
    border-radius: 4px;
    background: var(--c-good);
  }
  .mfill.low {
    background: color-mix(in srgb, var(--c-hrv) 80%, transparent);
  }
  .mfill.high {
    background: var(--c-fair);
  }
  .mval {
    text-align: right;
    font-weight: 600;
  }
  .prs {
    width: 100%;
    border-collapse: collapse;
    font-size: 13.5px;
  }
  .prs th {
    text-align: left;
    font-size: 11.5px;
    font-weight: 600;
    color: var(--text-3);
    padding: 0 0 8px;
  }
  .prs td {
    padding: 9px 0;
    border-top: 1px solid var(--line);
  }
  .prs td:first-child {
    padding-right: 12px;
  }
  .r {
    text-align: right;
    padding-left: 12px;
  }
  .strong {
    font-weight: 650;
  }
  .ex {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .ex-title {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .ex-val {
    font-size: 24px;
    font-weight: 650;
    letter-spacing: -0.02em;
  }
  .ex-val small {
    margin-left: 3px;
    font-size: 13px;
    color: var(--text-3);
  }
  .up {
    color: var(--good-text);
  }
  .down {
    color: var(--fair-text);
  }
  @media (max-width: 1100px) {
    .kpis,
    .four {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }
  @media (max-width: 860px) {
    .two {
      grid-template-columns: 1fr;
    }
  }
</style>
