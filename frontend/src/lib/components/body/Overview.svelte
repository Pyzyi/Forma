<script lang="ts">
  import { get } from "../../api";
  import { FAT_METHODS, GIRTHS, exact, perDay, signed } from "../../body";
  import { dayTitle, n, shortDate } from "../../format";
  import { app } from "../../app.svelte";
  import { link } from "../../router.svelte";
  import type { BodyData, BodyEntry, LabData, Strength } from "../../types";
  import Chart from "../Chart.svelte";
  import Icon from "../Icon.svelte";
  import EntryForm from "./EntryForm.svelte";
  import RangePick from "./RangePick.svelte";

  let { body, labs, range = $bindable(), onchange }: { body: BodyData; labs: LabData; range: number; onchange: () => void } = $props();

  let entry = $state.raw<BodyEntry | null | undefined>(undefined);
  let strength = $state.raw<Strength | null>(null);
  get<Strength>("/api/training/strength?weeks=8").then((s) => (strength = s)).catch(() => undefined);

  const weight = $derived(body.latest.weight_kg);
  const belly = $derived(body.latest.abdomen_cm ? { label: "Bauchumfang", ...body.latest.abdomen_cm } : body.latest.waist_cm ? { label: "Taillenumfang", ...body.latest.waist_cm } : null);
  const from = $derived(body.start < "1950" ? (body.trend[0]?.[0] ?? body.start) : body.start);
  const chart = $derived(perDay(body.trend, from, body.end));
  const dots = $derived(perDay(body.series.weight_kg ?? [], from, body.end).values);

  const changes = $derived.by(() => {
    const out: { text: string; source: string }[] = [];
    const girths = GIRTHS.map((g) => ({ label: g.label, d: body.latest[g.key] }))
      .filter((g) => g.d?.delta && Math.abs(g.d.delta) >= 0.3)
      .sort((a, b) => Math.abs(b.d!.delta!) - Math.abs(a.d!.delta!))
      .slice(0, 3);
    for (const g of girths) out.push({ text: `${g.label} ${signed(g.d!.delta!)} cm`, source: `seit ${shortDate(g.d!.since!)}` });
    const best = Object.entries(strength?.exercise_history ?? {})
      .map(([title, h]) => ({ title, gain: (h.at(-1)?.e1rm ?? 0) - (h[0]?.e1rm ?? 0), since: h[0]?.date }))
      .filter((x) => x.gain >= 1)
      .sort((a, b) => b.gain - a.gain)[0];
    if (best) out.push({ text: `${best.title} ${signed(best.gain)} kg geschätztes Maximum`, source: `seit ${shortDate(best.since)}` });
    return out;
  });

  const newest = $derived(labs.reports[0]);
  /** Results of the newest report, those outside the range first. */
  const recent = $derived(
    labs.groups
      .flatMap((g) => g.items)
      .map((i) => ({ i, p: i.history.at(-1)! }))
      .filter((x) => x.p.report_id === newest?.id)
      .sort((a, b) => Number(b.p.status === "low" || b.p.status === "high") - Number(a.p.status === "low" || a.p.status === "high"))
      .slice(0, 5),
  );
  const POSITION = { low: "unter dem Referenzbereich", high: "über dem Referenzbereich", in: "im Referenzbereich" };
</script>

<div class="bar">
  <RangePick bind:range />
  <button class="btn btn-primary" onclick={() => (entry = null)}><Icon name="plus" size={16} />Messung eintragen</button>
</div>

<div class="grid kpis">
  <section class="card">
    <p class="small muted">Gewicht (Trend)</p>
    <p class="big num">{body.trend.length ? n(body.trend.at(-1)![1], 1) : weight ? n(weight.value, 1) : "–"}<small>kg</small></p>
    <p class="tiny faint">{body.rate_kg_week !== null ? `${signed(body.rate_kg_week)} kg pro Woche` : weight ? `zuletzt ${shortDate(weight.day)}` : "Noch keine Messung"}</p>
  </section>
  <section class="card">
    <p class="small muted">{belly?.label ?? "Bauchumfang"}</p>
    <p class="big num">{belly ? n(belly.value, 1) : "–"}<small>cm</small></p>
    <p class="tiny faint">{belly?.since ? `${signed(belly.delta ?? 0)} cm seit ${shortDate(belly.since)}` : belly ? `gemessen ${shortDate(belly.day)}` : "Noch keine Messung"}</p>
  </section>
  <section class="card">
    <p class="small muted">Körperfett</p>
    {#if body.fat_range}
      {const r = $derived(body.fat_range)}
      <p class="big num">{Math.round(r.low) === Math.round(r.high) ? n(r.low, 1) : `${n(r.low)}–${n(r.high)}`}<small>%</small></p>
      <p class="tiny faint">{r.methods.length > 1 ? `Spanne aus ${r.methods.length} Methoden` : `Schätzung: ${FAT_METHODS[r.methods[0]]}`}</p>
    {:else}
      <p class="big num">–<small>%</small></p>
      <p class="tiny faint">Schätzung über Umfänge: Hals und Bauch, bei Frauen Hals, Taille und Hüfte</p>
    {/if}
  </section>
  <section class="card">
    <p class="small muted">Blutdruck</p>
    <p class="big num">{body.latest.systolic ? `${n(body.latest.systolic.value)}/${n(body.latest.diastolic?.value)}` : "–"}<small>mmHg</small></p>
    <p class="tiny faint">{body.latest.systolic ? `gemessen ${shortDate(body.latest.systolic.day)}` : "Noch keine Messung"}</p>
  </section>
</div>

<div class="grid two">
  <section class="card">
    <div class="card-head"><h2 class="title">Gewicht</h2><span class="tiny faint">Punkte: gemessen · Linie: Trend</span></div>
    <Chart values={chart.values} labels={chart.labels} {dots} color="var(--c-hrv)" unit="kg" digits={1} height={210} />
    <h2 class="title sub">Was sich gerade verändert</h2>
    {#each changes as c (c.text)}
      <div class="line"><span class="small">{c.text}</span><span class="tiny faint">{c.source}</span></div>
    {:else}
      <p class="small muted">Sobald sich ein Umfang oder eine Kraftleistung messbar verändert, steht es hier.</p>
    {/each}
    {#if body.next_girth}
      <div class="line">
        <span class="small">Nächste Umfangsmessung</span>
        <span class="tiny faint">{body.next_girth <= app.today ? "jetzt fällig" : dayTitle(body.next_girth, app.today)}, alle 2 Wochen</span>
      </div>
    {/if}
  </section>

  <section class="card">
    <div class="card-head"><h2 class="title">Blutwerte</h2>{#if newest}<span class="tiny faint">{shortDate(newest.day)}</span>{/if}</div>
    {#each recent as { i, p } (i.key)}
      <div class="line">
        <span class="small name">{i.name}<br /><span class={["tiny", p.status === "low" || p.status === "high" ? "out" : "faint"]}>{p.status ? POSITION[p.status] : "ohne Vergleich"}</span></span>
        <strong class="num small">{p.comparator ?? ""} {exact(p.value)} {i.unit}</strong>
      </div>
    {:else}
      <p class="small muted">Lade einen Laborbefund als PDF hoch oder trage Werte von Hand ein. Forma zeigt dir dann, wie sie sich entwickeln.</p>
    {/each}
    <a class="btn more" href="/body?tab=labs" {@attach link}>{newest ? "Alle Blutwerte" : "Befund hinzufügen"}</a>
  </section>
</div>

<EntryForm bind:entry onsaved={onchange} />

<style>
  .bar {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: var(--s-4);
  }
  .kpis {
    grid-template-columns: repeat(4, minmax(0, 1fr));
    margin-bottom: var(--s-4);
  }
  .big {
    font-size: 28px;
    font-weight: 650;
    letter-spacing: -0.03em;
    margin: 2px 0;
    white-space: nowrap;
  }
  .big small {
    margin-left: 5px;
    font-size: 14px;
    font-weight: 500;
    letter-spacing: 0;
    color: var(--text-3);
  }
  .two {
    grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr);
    align-items: start;
  }
  .sub {
    margin: 20px 0 6px;
  }
  .line {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    padding: 11px 0;
    border-top: 1px solid var(--line);
  }
  .line > :last-child {
    text-align: right;
    flex: 0 1 auto;
  }
  .name {
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .out {
    color: var(--warn-text);
    font-weight: 600;
  }
  .more {
    margin-top: 16px;
  }
  @media (max-width: 1100px) {
    .kpis {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }
  @media (max-width: 860px) {
    .two {
      grid-template-columns: minmax(0, 1fr);
    }
    .kpis .card {
      padding: 16px;
    }
    .big {
      font-size: 24px;
    }
  }
  @media (max-width: 350px) {
    .big {
      font-size: 20px;
    }
    .big small {
      margin-left: 3px;
      font-size: 11px;
    }
  }
</style>
