<script lang="ts">
  import ErrorCard from "../lib/components/ErrorCard.svelte";
  import { ApiError, get, post } from "../lib/api";
  import { app } from "../lib/app.svelte";
  import { avg, clockTime, hm, longDate, n, zoneColor, textColor } from "../lib/format";
  import { link } from "../lib/router.svelte";
  import { HRV_STATUS, LOAD_STATE, ZONE_LABEL, labelOf } from "../lib/labels";
  import { whenLabel } from "../lib/plan";
  import type { Brief, Dashboard } from "../lib/types";
  import CourseChart from "../lib/components/CourseChart.svelte";
  import ExerciseList from "../lib/components/ExerciseList.svelte";
  import Icon from "../lib/components/Icon.svelte";
  import Ring from "../lib/components/Ring.svelte";
  import SessionDetail from "../lib/components/SessionDetail.svelte";
  import SessionRow from "../lib/components/SessionRow.svelte";
  import Sparkline from "../lib/components/Sparkline.svelte";
  import Spinner from "../lib/components/Spinner.svelte";
  import SyncButton from "../lib/components/SyncButton.svelte";

  type CoachStatus = { configured: boolean; consent: boolean; ask_plan: boolean };

  let data = $state<Dashboard | null>(null);
  let error = $state<string | null>(null);
  let coach = $state<CoachStatus | null>(null);
  let brief = $state<Brief | null>(null);
  let briefBusy = $state(false);
  let selected = $state<string | null>(null);

  async function load() {
    try {
      [data, coach] = await Promise.all([get<Dashboard>("/api/dashboard"), get<CoachStatus>("/api/coach/status")]);
      brief = (await get<{ brief: Brief | null }>("/api/coach/brief")).brief;
      error = null;
    } catch (e) {
      error = e instanceof ApiError ? e.message : "Daten konnten nicht geladen werden.";
    }
  }

  $effect(() => {
    void app.dataVersion;
    load();
  });

  async function makeBrief() {
    briefBusy = true;
    try {
      brief = (await post<{ brief: Brief }>("/api/coach/brief")).brief;
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Briefing fehlgeschlagen.", "error");
    } finally {
      briefBusy = false;
    }
  }

  const hour = $derived(new Date(app.clock).getHours());
  const greeting = $derived(hour >= 4 && hour < 11 ? "Guten Morgen" : hour >= 11 && hour < 18 ? "Guten Tag" : "Guten Abend");

  const rec = $derived(data?.recovery ?? null);
  const recColor = $derived(zoneColor(rec?.zone));
  const sleepH = $derived(hm(data?.sleep?.total_s));
  const sleepPct = $derived(data?.sleep?.total_s ? Math.min(100, (data.sleep.total_s / 3600 / (data.sleep_goal_h || 8)) * 100) : null);
  const stages = $derived.by(() => {
    const s = data?.sleep;
    if (!s?.total_s) return [];
    const total = (s.deep_s ?? 0) + (s.light_s ?? 0) + (s.rem_s ?? 0) + (s.awake_s ?? 0) || 1;
    return [
      { k: "Tief", v: s.deep_s ?? 0, c: "#4b48d6" },
      { k: "Leicht", v: s.light_s ?? 0, c: "#7d7aff" },
      { k: "REM", v: s.rem_s ?? 0, c: "#5ac8fa" },
      { k: "Wach", v: s.awake_s ?? 0, c: "#ff9f0a" },
    ].map((x) => ({ ...x, pct: (x.v / total) * 100 }));
  });
  const hrvAvg = $derived(data ? avg(data.series.hrv.slice(0, -1)) : null);
  const rhrAvg = $derived(data ? avg(data.series.resting_hr.slice(0, -1)) : null);
  const loadInfo = $derived(LOAD_STATE[data?.load.state ?? "unknown"]);
  const loadPos = $derived(data?.load.ratio ? Math.max(0, Math.min(100, ((data.load.ratio - 0.4) / 1.6) * 100)) : null);
  const stepPct = $derived(data?.steps && data.step_goal ? Math.min(100, (data.steps / data.step_goal) * 100) : null);

  const plan = $derived(data?.training_plan ?? null);
  const nextUp = $derived(plan?.planned ? plan.upcoming[0] : undefined);
  const MAX_EXERCISES = 6;

  const COMP = [
    { key: "hrv", label: "HRV", color: "var(--c-hrv)" },
    { key: "rhr", label: "Ruhepuls", color: "var(--c-heart)" },
    { key: "sleep", label: "Schlaf", color: "var(--c-sleep)" },
  ] as const;

  function delta(cur: number | null | undefined, base: number | null): { text: string; up: boolean } | null {
    if (cur === null || cur === undefined || base === null) return null;
    const d = Math.round(cur - base);
    if (d === 0) return null;
    return { text: `${d >= 0 ? "+" : "−"}${n(Math.abs(d))}`, up: d >= 0 };
  }
</script>

<div class="page">
  <header class="page-head">
    <div>
      <p class="eyebrow">{longDate(new Date(app.clock))}</p>
      <h1 class="title-xl">{greeting}</h1>
    </div>
    <span class="mobile-sync"><SyncButton /></span>
  </header>

  {#if error && data}<p class="stale small" role="status">{error} Du siehst den letzten Stand.</p>{/if}
  {#if error && !data}
    <ErrorCard message={error} />
  {:else if !data}
    <div class="grid top">
      <div class="skeleton sk-hero"></div>
      <div class="skeleton sk-hero"></div>
    </div>
    <div class="grid tiles">{#each [0, 1, 2, 3] as i (i)}<div class="skeleton sk-tile"></div>{/each}</div>
  {:else if !data.has_data}
    <div class="card empty-state">
      {#if app.sync?.running}<Spinner size={28} />{:else}<Icon name="refresh" size={28} />{/if}
      <h2 class="title">{app.sync?.running ? "Deine Daten werden synchronisiert" : "Noch keine Daten"}</h2>
      <p class="muted small">{app.sync?.running ? app.sync.message || "Das kann beim ersten Mal einige Minuten dauern." : "Starte eine Synchronisation, um deine Garmin- und Hevy-Daten zu laden."}</p>
      {#if app.sync?.running}
        <div class="bar"><span style:width={`${Math.round((app.sync.progress || 0.02) * 100)}%`}></span></div>
      {:else}
        <div class="empty-actions">
          <button class="btn btn-primary" onclick={() => app.startSync()}>Jetzt synchronisieren</button>
          <a class="btn btn-ghost" href="/settings?tab=connections" {@attach link}>Verbindungen verwalten</a>
        </div>
      {/if}
    </div>
  {:else}
    <div class="grid top">
      <section class="card hero tappable" aria-label="Erholung">
        <Ring value={rec?.score ?? null} color={recColor} size={176} stroke={15}>
          <div class="ring-text">
            <span class="display num">{rec ? rec.score : "–"}</span>
            <span class="ring-sub" style:color={textColor(recColor)}>{rec ? ZONE_LABEL[rec.zone] : "keine Daten"}</span>
          </div>
        </Ring>
        <div class="hero-side">
          <div>
            <a class="eyebrow more stretch" href="/metric?m=recovery" {@attach link}>Erholung <Icon name="chevronRight" size={13} /></a>
            <p class="hero-copy">
              {#if !rec}Die Daten der letzten Nacht fehlen noch. Sie erscheinen, sobald deine Uhr mit Garmin Connect abgeglichen hat.
              {:else if rec.zone === "high"}Dein Körper ist gut erholt – ein guter Tag für hohe Intensität.
              {:else if rec.zone === "medium"}Solide Basis. Trainiere wie geplant, aber höre auf dein Körpergefühl.
              {:else}Dein Körper braucht Erholung. Leichte Bewegung oder Ruhetag empfohlen.{/if}
            </p>
          </div>
          <div class="comps">
            {#each COMP as c (c.key)}
              {const v = $derived(rec?.components[c.key])}
              <div class="comp">
                <span class="comp-label">{c.label}</span>
                <span class="comp-track"><span class="comp-fill" style:width={`${v ?? 0}%`} style:background={c.color}></span></span>
                <span class="comp-val num">{v ?? "–"}</span>
              </div>
            {/each}
          </div>
        </div>
      </section>

      <section class="card brief" aria-label="Coach-Briefing">
        <div class="card-head">
          <span class="row"><span class="ai-dot"><Icon name="sparkle" size={14} /></span><span class="title">Tagesbriefing</span></span>
          {#if brief}<button class="icon-btn" title="Neu erstellen" aria-label="Briefing neu erstellen" onclick={makeBrief} disabled={briefBusy}>{#if briefBusy}<Spinner />{:else}<Icon name="refresh" size={16} />{/if}</button>{/if}
        </div>
        {#if brief}
          <h3 class="brief-head">{brief.content.headline}</h3>
          <p class="muted small">{brief.content.status}</p>
          <div class="reco">
            <span class="eyebrow">Empfehlung</span>
            <p class="small">{brief.content.recommendation}</p>
          </div>
          {#if brief.content.focus.length}
            <ul class="focus">{#each brief.content.focus as f, i (i)}<li class="small">{f}</li>{/each}</ul>
          {/if}
          {#if coach?.ask_plan}
            <p class="tiny faint">Der Coach kennt deinen Trainingsplan noch nicht. <a class="inline" href="/coach" {@attach link}>Freigabe ansehen</a></p>
          {/if}
        {:else if coach?.configured && coach.consent}
          <div class="brief-empty">
            <p class="muted small">Dein Coach analysiert Erholung, Belastung und letzte Einheiten und gibt dir eine klare Empfehlung für heute.</p>
            <button class="btn btn-primary" onclick={makeBrief} disabled={briefBusy}>{#if briefBusy}<Spinner />{/if} Briefing erstellen</button>
          </div>
        {:else}
          <div class="brief-empty">
            <p class="muted small">Aktiviere den KI-Coach, um tägliche Empfehlungen auf Basis deiner Daten zu erhalten.</p>
            <a class="btn" href="/settings?tab=ai" {@attach link}>KI-Coach einrichten</a>
          </div>
        {/if}
      </section>
    </div>

    <a class="card myday" href="/day" {@attach link}>
      <div class="card-head">
        <span class="title">Mein Tag</span>
        <span class="row small muted num">{data.course.hr_latest ? `${data.course.hr_latest[1]} bpm um ${clockTime(data.course.hr_latest[0])}` : "Verlauf ansehen"}<Icon name="chevronRight" size={15} /></span>
      </div>
      {#if data.course.hr.length}
        <CourseChart points={data.course.hr} bands={data.course.bands} color="var(--c-heart)" label="Herzfrequenz heute" height={112} preview />
        {#if data.course.bands.length}
          <div class="legend">{#each data.course.bands as b, i (i)}<span><i style:background={b.kind === "sleep" ? "var(--c-sleep)" : "var(--c-activity)"}></i>{b.title}</span>{/each}</div>
        {/if}
      {:else}
        <p class="small muted">Puls, Body Battery, Schritte und Schlaf auf einer Zeitachse. Der Verlauf von heute erscheint nach der nächsten Synchronisation.</p>
      {/if}
    </a>

    {#if plan}
      <section class="card tappable next" aria-label="Nächstes Training">
        <div class="card-head">
          <span class="row"><span class="tile-ico" style:color="var(--c-activity)"><Icon name="training" size={16} /></span><span class="title">Nächstes Training</span></span>
          <a class="row small muted stretch" href="/training?tab=plan" {@attach link}>{plan.planned ? "Zum Plan" : "Plan anlegen"}<Icon name="chevronRight" size={15} /></a>
        </div>
        {#if plan.planned && nextUp}
          <p class="next-title">{nextUp.title}<span class="pill">{whenLabel(nextUp.date, app.clock)}</span></p>
          {#if plan.done_today.length}<p class="small done"><Icon name="check" size={14} /> Heute erledigt: {plan.done_today.join(", ")}</p>
          {:else if plan.rest_today}<p class="small muted">Heute ist laut Plan Ruhetag.</p>{/if}
          {#if plan.missing}<p class="small muted">Eine Routine deines Plans gibt es in Hevy nicht mehr. Bitte passe den Plan an.</p>{/if}
          <ExerciseList exercises={nextUp.exercises.slice(0, MAX_EXERCISES)} />
          {#if nextUp.exercises.length > MAX_EXERCISES}<p class="tiny faint">und {nextUp.exercises.length - MAX_EXERCISES} weitere</p>{/if}
        {:else if plan.planned}
          <p class="small muted">Die Routinen deines Plans gibt es in Hevy nicht mehr. Wähle neue aus.</p>
        {:else}
          <p class="small muted">Deine Routinen aus Hevy sind da. Lege fest, wann du was trainierst, dann siehst du hier die nächste Einheit mit deinen letzten Gewichten.</p>
        {/if}
      </section>
    {/if}

    <div class="grid tiles">
      <a class="card tile" href="/metric?m=sleep" {@attach link}>
        <div class="tile-head"><span class="tile-ico" style:color="var(--c-sleep)"><Icon name="sleep" size={16} /></span><span class="eyebrow">Schlaf</span>{#if data.sleep?.score}<span class="pill num">Score {data.sleep.score}</span>{/if}<span class="go"><Icon name="chevronRight" size={14} /></span></div>
        <p class="metric num">{#if sleepH}{sleepH.h}<small>h</small> {sleepH.m}<small>min</small>{:else}–{/if}</p>
        {#if stages.length}
          <div class="stages" aria-label="Schlafphasen">{#each stages as s (s.k)}<span style:width={`${s.pct}%`} style:background={s.c} title={`${s.k} ${Math.round(s.pct)} %`}></span>{/each}</div>
          <div class="legend">{#each stages.slice(0, 3) as s (s.k)}<span><i style:background={s.c}></i>{s.k} {Math.round(s.pct)} %</span>{/each}</div>
        {/if}
        <p class="tiny faint">{sleepPct !== null ? `${Math.round(sleepPct)} % von ${n(data.sleep_goal_h, 1)} h Ziel` : "Kein Schlaf erfasst"}</p>
      </a>

      <a class="card tile" href="/metric?m=hrv" {@attach link}>
        <div class="tile-head"><span class="tile-ico" style:color="var(--c-hrv)"><Icon name="hrv" size={16} /></span><span class="eyebrow">HRV</span>{#if data.hrv?.status}<span class="pill">{labelOf(HRV_STATUS, data.hrv.status)}</span>{/if}<span class="go"><Icon name="chevronRight" size={14} /></span></div>
        <p class="metric num">{data.hrv?.last_night ?? "–"}{#if data.hrv?.last_night}<small>ms</small>{/if}
          {#if delta(data.hrv?.last_night, hrvAvg)}{const d = $derived(delta(data.hrv?.last_night, hrvAvg))}<span class={["delta", { pos: d?.up }]}>{d?.text}</span>{/if}
        </p>
        <Sparkline values={data.series.hrv} color="var(--c-hrv)" band={data.hrv?.baseline_low && data.hrv?.baseline_high ? [data.hrv.baseline_low, data.hrv.baseline_high] : null} />
        <p class="tiny faint">14 Tage{data.hrv?.baseline_low && data.hrv.baseline_high ? ` · Baseline ${data.hrv.baseline_low}–${data.hrv.baseline_high} ms` : ""}</p>
      </a>

      <a class="card tile" href="/metric?m=heart" {@attach link}>
        <div class="tile-head"><span class="tile-ico" style:color="var(--c-heart)"><Icon name="heart" size={16} /></span><span class="eyebrow">Ruhepuls</span><span class="go"><Icon name="chevronRight" size={14} /></span></div>
        <p class="metric num">{data.resting_hr ?? "–"}{#if data.resting_hr}<small>bpm</small>{/if}
          {#if delta(data.resting_hr, rhrAvg)}{const d = $derived(delta(data.resting_hr, rhrAvg))}<span class={["delta", { pos: !d?.up }]}>{d?.text}</span>{/if}
        </p>
        <Sparkline values={data.series.resting_hr} color="var(--c-heart)" />
        <p class="tiny faint">14 Tage{rhrAvg ? ` · Ø ${n(rhrAvg)} bpm` : ""}</p>
      </a>

      <a class="card tile" href="/metric?m=battery" {@attach link}>
        <div class="tile-head"><span class="tile-ico" style:color="var(--c-battery)"><Icon name="battery" size={16} /></span><span class="eyebrow">Body Battery</span><span class="go"><Icon name="chevronRight" size={14} /></span></div>
        <p class="metric num">{data.body_battery.latest ?? "–"}<small>/ 100</small></p>
        <div class="bb">
          <span class="bb-range" style:left={`${data.body_battery.low ?? 0}%`} style:width={`${Math.max(0, (data.body_battery.high ?? 0) - (data.body_battery.low ?? 0))}%`}></span>
          {#if data.body_battery.latest !== null && data.body_battery.latest !== undefined}<span class="bb-now" style:left={`${data.body_battery.latest}%`}></span>{/if}
        </div>
        <p class="tiny faint">Hoch {data.body_battery.high ?? "–"} · Tief {data.body_battery.low ?? "–"} {#if data.body_battery.charged != null || data.body_battery.drained != null}
            · +{data.body_battery.charged ?? "–"} / −{data.body_battery.drained ?? "–"}{/if}</p>
      </a>
    </div>

    <div class="grid trio">
      <section class="card">
        <div class="card-head"><span class="row"><span class="tile-ico" style:color="var(--c-load)"><Icon name="bolt" size={16} /></span><span class="title">Belastung</span></span><span class="pill" style:color={textColor(loadInfo.color)}>{loadInfo.label}</span></div>
        <div class="load-nums">
          <div><span class="metric num">{n(data.load.acute)}</span><span class="tiny faint">akut · 7 Tage</span></div>
          <div><span class="metric num dim">{n(data.load.chronic)}</span><span class="tiny faint">Ø Woche · 28 Tage</span></div>
          <div><span class="metric num dim">{data.load.ratio ? n(data.load.ratio, 2) : "–"}</span><span class="tiny faint">Verhältnis</span></div>
        </div>
        <div class="gauge" aria-hidden="true">
          <span class="g1"></span><span class="g2"></span><span class="g3"></span><span class="g4"></span>
          {#if loadPos !== null}<i style:left={`${loadPos}%`}></i>{/if}
        </div>
        <p class="tiny faint">{loadInfo.hint}</p>
      </section>

      <section class="card tappable">
        <div class="card-head"><span class="row"><span class="tile-ico" style:color="var(--c-activity)"><Icon name="steps" size={16} /></span><span class="title">Aktivität</span></span><a class="go stretch" href="/metric?m=steps" {@attach link} aria-label="Schritte im Detail"><Icon name="chevronRight" size={16} /></a></div>
        <div class="activity">
          <Ring value={stepPct} size={92} stroke={9} color="var(--c-activity)">
            <span class="small num">{stepPct !== null ? `${Math.round(stepPct)} %` : "–"}</span>
          </Ring>
          <div class="act-list">
            <div><span class="num strong">{n(data.steps)}</span><span class="tiny faint"> / {n(data.step_goal)} Schritte</span></div>
            <div><span class="num strong">{n(data.calories_active)}</span><span class="tiny faint"> aktive kcal · {n(data.calories_total)} gesamt</span></div>
            {#if data.calories_eaten}<div><span class="num strong">{n(data.calories_eaten)}</span><span class="tiny faint">{data.calories_goal ? ` / ${n(data.calories_goal)}` : ""} kcal gegessen</span></div>{/if}
            <div><span class="num strong">{n(data.intensity_minutes_week)}</span><span class="tiny faint"> / 150 Intensitätsminuten (7 T)</span></div>
          </div>
        </div>
      </section>

      <section class="card tappable">
        <div class="card-head"><span class="row"><span class="tile-ico" style:color="var(--c-stress)"><Icon name="stress" size={16} /></span><span class="title">Vitalwerte</span></span><a class="go stretch" href="/metric?m=battery" {@attach link} aria-label="Stress im Detail"><Icon name="chevronRight" size={16} /></a></div>
        <div class="vitals">
          <div><span class="eyebrow">Stress Ø</span><span class="metric num">{data.stress_avg ?? "–"}</span></div>
          <div><span class="eyebrow">SpO₂ Ø</span><span class="metric num">{data.spo2_avg ?? "–"}<small>%</small></span></div>
          <div><span class="eyebrow">Atmung</span><span class="metric num">{data.respiration_avg ? n(data.respiration_avg, 1) : "–"}<small>/min</small></span></div>
          <div><span class="eyebrow">VO2max</span><span class="metric num">{data.vo2max ? n(data.vo2max) : "–"}</span></div>
        </div>
      </section>
    </div>

    <section class="card sessions">
      <div class="card-head">
        <span class="title">Letzte Einheiten</span>
        <a class="btn btn-ghost btn-sm" href="/training" {@attach link}>Alle <Icon name="chevronRight" size={14} /></a>
      </div>
      {#if data.recent_sessions.length}
        {#each data.recent_sessions as s (s.id)}<SessionRow {s} onclick={() => (selected = s.id)} />{/each}
      {:else}
        <p class="muted small">In den letzten zwei Wochen wurden keine Einheiten erfasst.</p>
      {/if}
    </section>
  {/if}
</div>

<SessionDetail bind:id={selected} />

<style>
  .next {
    margin-bottom: var(--s-4);
  }
  .next .card-head {
    margin-bottom: 8px;
  }
  .next-title {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 10px;
    font-size: 20px;
    font-weight: 650;
    letter-spacing: -0.02em;
    overflow-wrap: anywhere;
  }
  .next .done {
    display: flex;
    align-items: center;
    gap: 6px;
    color: var(--text-2);
  }
  .inline {
    color: var(--text-2);
    text-decoration: underline;
  }
  .stale {
    margin: 0 0 var(--s-4);
    color: var(--fair-text);
  }
  .top {
    grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr);
    margin-bottom: var(--s-4);
  }
  .tiles {
    grid-template-columns: repeat(4, minmax(0, 1fr));
    margin-bottom: var(--s-4);
  }
  .trio {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    margin-bottom: var(--s-4);
  }
  .sk-hero {
    height: 260px;
  }
  .sk-tile {
    height: 180px;
  }
  .hero {
    display: flex;
    align-items: center;
    gap: 32px;
    padding: 28px;
  }
  .ring-text {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 6px;
  }
  .ring-sub {
    font-size: 13px;
    font-weight: 600;
  }
  .hero-side {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }
  .hero-copy {
    margin-top: 6px;
    font-size: 15.5px;
    line-height: 1.45;
  }
  .comps {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .comp {
    display: grid;
    grid-template-columns: 72px 1fr 28px;
    align-items: center;
    gap: 12px;
    font-size: 13px;
  }
  .comp-label {
    color: var(--text-2);
  }
  .comp-track {
    height: 6px;
    border-radius: 3px;
    background: var(--fill-2);
    overflow: hidden;
  }
  .comp-fill {
    display: block;
    height: 100%;
    border-radius: 3px;
    transition: width 1s var(--ease);
  }
  .comp-val {
    text-align: right;
    font-weight: 600;
  }
  .brief {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .brief .card-head {
    margin-bottom: 4px;
  }
  .ai-dot {
    width: 26px;
    height: 26px;
    border-radius: 8px;
    display: grid;
    place-items: center;
    background: linear-gradient(135deg, color-mix(in srgb, var(--c-sleep) 35%, transparent), color-mix(in srgb, var(--c-hrv) 35%, transparent));
  }
  .brief-head {
    font-size: 17px;
    font-weight: 650;
    letter-spacing: -0.01em;
    line-height: 1.35;
  }
  .reco {
    padding: 12px 14px;
    border-radius: var(--r-md);
    background: var(--fill);
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .focus {
    margin: 0;
    padding-left: 18px;
    color: var(--text-2);
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .brief-empty {
    flex: 1;
    display: flex;
    flex-direction: column;
    justify-content: center;
    align-items: flex-start;
    gap: 16px;
  }
  .tile {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .tile-head {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .tile-head .pill {
    margin-left: auto;
  }
  .tile-ico {
    display: inline-grid;
  }
  .mobile-sync {
    display: none;
  }
  .myday {
    display: block;
    margin-bottom: var(--s-4);
  }
  .myday .card-head {
    margin-bottom: 6px;
  }
  .myday .row {
    gap: 6px;
  }
  .myday .legend {
    flex-wrap: wrap;
    margin-top: 8px;
  }
  .more {
    display: inline-flex;
    align-items: center;
    gap: 3px;
  }
  .go {
    display: inline-grid;
    color: var(--text-3);
  }
  .tile-head .go {
    margin-left: auto;
  }
  .tile-head .pill + .go {
    margin-left: 0;
  }
  a.tile,
  a.myday {
    transition: background 0.15s var(--ease);
  }
  @media (hover: hover) {
    a.tile:hover,
    a.myday:hover {
      background: var(--card-hover);
    }
  }
  .metric {
    font-size: 30px;
    font-weight: 650;
    letter-spacing: -0.03em;
    line-height: 1.1;
    display: flex;
    align-items: baseline;
    gap: 3px;
  }
  .metric small {
    font-size: 14px;
    font-weight: 550;
    color: var(--text-3);
    letter-spacing: 0;
    margin-right: 4px;
  }
  .metric.dim {
    color: var(--text-2);
  }
  .delta {
    margin-left: 8px;
    font-size: 12.5px;
    font-weight: 600;
    color: var(--poor-text);
    letter-spacing: 0;
  }
  .delta.pos {
    color: var(--good-text);
  }
  .stages {
    display: flex;
    height: 8px;
    border-radius: 4px;
    overflow: hidden;
    gap: 2px;
  }
  .stages span {
    display: block;
    height: 100%;
  }
  .legend {
    display: flex;
    gap: 12px;
    font-size: 11.5px;
    color: var(--text-2);
  }
  .legend i {
    display: inline-block;
    width: 7px;
    height: 7px;
    border-radius: 2px;
    margin-right: 5px;
  }
  .bb {
    position: relative;
    height: 8px;
    border-radius: 4px;
    background: var(--fill-2);
    margin: 14px 0 8px;
  }
  .bb-range {
    position: absolute;
    top: 0;
    bottom: 0;
    border-radius: 4px;
    background: color-mix(in srgb, var(--c-battery) 45%, transparent);
  }
  .bb-now {
    position: absolute;
    top: -4px;
    width: 4px;
    height: 16px;
    border-radius: 2px;
    background: var(--c-battery);
    transform: translateX(-50%);
    box-shadow: 0 0 0 3px var(--card);
  }
  .load-nums {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px;
  }
  .load-nums > div {
    display: flex;
    flex-direction: column;
  }
  .load-nums .metric {
    font-size: 24px;
  }
  .gauge {
    position: relative;
    display: grid;
    grid-template-columns: 25fr 31.25fr 12.5fr 31.25fr;
    gap: 3px;
    margin: 18px 0 10px;
  }
  .gauge span {
    height: 6px;
    border-radius: 3px;
  }
  .g1 {
    background: color-mix(in srgb, var(--c-hrv) 55%, transparent);
  }
  .g2 {
    background: color-mix(in srgb, var(--c-good) 70%, transparent);
  }
  .g3 {
    background: color-mix(in srgb, var(--c-fair) 70%, transparent);
  }
  .g4 {
    background: color-mix(in srgb, var(--c-poor) 60%, transparent);
  }
  .gauge i {
    position: absolute;
    top: -5px;
    width: 4px;
    height: 16px;
    border-radius: 2px;
    background: var(--text);
    transform: translateX(-50%);
    box-shadow: 0 0 0 3px var(--card);
  }
  .activity {
    display: flex;
    align-items: center;
    gap: 20px;
  }
  .act-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    min-width: 0;
  }
  .strong {
    font-weight: 650;
    font-size: 15px;
    margin-right: 4px;
  }
  .vitals {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px 12px;
  }
  .vitals > div {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .vitals .metric {
    font-size: 24px;
  }
  .sessions {
    padding-bottom: 10px;
  }
  .sessions .card-head {
    margin-bottom: 6px;
  }
  .empty-actions {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 8px;
  }
  .empty-state {
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    gap: 12px;
    padding: 56px 24px;
  }
  .bar {
    width: min(360px, 100%);
    height: 6px;
    border-radius: 3px;
    background: var(--fill-2);
    overflow: hidden;
    margin-top: 8px;
  }
  .bar span {
    display: block;
    height: 100%;
    background: var(--inverse);
    transition: width 0.6s var(--ease);
  }

  @media (max-width: 1180px) {
    .tiles {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .trio {
      grid-template-columns: 1fr 1fr;
    }
    .trio > :last-child {
      grid-column: span 2;
    }
  }
  @media (max-width: 960px) {
    .top {
      grid-template-columns: 1fr;
    }
  }
  @media (max-width: 860px) {
    .mobile-sync {
      display: block;
    }
  }
  @media (max-width: 640px) {
    .tile {
      padding: 14px;
      gap: 8px;
    }
    .tile .metric {
      font-size: 25px;
    }
    .tile .legend,
    .tile .pill {
      display: none;
    }
    .tile .go {
      margin-left: auto !important;
    }
    .hero {
      flex-direction: column;
      align-items: stretch;
      gap: 20px;
      padding: 22px;
    }
    .hero :global(.ring) {
      align-self: center;
    }
    .tiles {
      gap: var(--s-3);
    }
    .trio {
      grid-template-columns: 1fr;
    }
    .trio > :last-child {
      grid-column: auto;
    }
  }
</style>
