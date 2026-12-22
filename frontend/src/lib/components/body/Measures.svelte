<script lang="ts">
  import { ApiError, del } from "../../api";
  import { app } from "../../app.svelte";
  import { FAT_METHODS, METRICS, perDay, signed } from "../../body";
  import { n, shortDate } from "../../format";
  import type { BodyData, BodyEntry, BodyMetric, BodyPoint } from "../../types";
  import Chart from "../Chart.svelte";
  import Icon from "../Icon.svelte";
  import Modal from "../Modal.svelte";
  import SourceBadge from "../SourceBadge.svelte";
  import EntryForm from "./EntryForm.svelte";
  import RangePick from "./RangePick.svelte";

  let { body, range = $bindable(), onchange }: { body: BodyData; range: number; onchange: () => void } = $props();

  let entry = $state.raw<BodyEntry | null | undefined>(undefined);
  let doomed = $state.raw<BodyEntry | null>(null);
  let busy = $state(false);
  let all = $state(false);

  const keys = $derived((Object.keys(METRICS) as BodyMetric[]).filter((k) => k !== "fat_percent" && k !== "weight_kg" && body.latest[k]));

  function plot(points: BodyPoint[]) {
    return perDay(points, body.start < "1950" && points.length ? points[0][0] : body.start, body.end);
  }

  const summary = (e: BodyEntry) =>
    (Object.keys(METRICS) as BodyMetric[])
      .filter((k) => e[k] !== undefined && k !== "diastolic")
      .map((k) => (k === "systolic" ? `Blutdruck ${n(e.systolic)}/${n(e.diastolic)}` : `${METRICS[k]!.label} ${n(e[k], METRICS[k]!.digits)} ${METRICS[k]!.unit}`))
      .join(" · ");

  async function remove() {
    if (!doomed) return;
    busy = true;
    try {
      await del(`/api/body/entries/${doomed.id}`);
      app.toast("Messung gelöscht", "success");
      doomed = null;
      onchange();
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Löschen fehlgeschlagen.", "error");
    } finally {
      busy = false;
    }
  }
</script>

<div class="bar">
  <RangePick bind:range />
  <button class="btn btn-primary" onclick={() => (entry = null)}><Icon name="plus" size={16} />Messung eintragen</button>
</div>

{#if !keys.length && !body.fat.length}
  <section class="card none">
    <Icon name="ruler" size={26} />
    <h2 class="title">Noch keine Maße</h2>
    <p class="muted small">Miss alle zwei Wochen deine Umfänge. Zusammen mit dem Gewicht siehst du dann, ob du Fett verlierst oder Muskeln aufbaust. Was du in Hevy unter „Maße“ einträgst, übernimmt Forma automatisch.</p>
  </section>
{:else}
  <div class="grid cards">
    {#each body.fat as f (f.method)}
      {const p = $derived(plot(f.points))}
      <section class="card">
        <div class="card-head"><h2 class="title">Körperfett</h2><span class="pill">{FAT_METHODS[f.method]}</span></div>
        <p class="value num">{n(f.value, 1)}<small>%</small></p>
        <p class="tiny faint">{shortDate(f.day)}</p>
        {#if f.points.length > 1}<Chart values={p.values} labels={p.labels} color="var(--c-activity)" unit="%" digits={1} height={130} />{/if}
      </section>
    {/each}
    {#each keys as k (k)}
      {const m = $derived(METRICS[k]!)}
      {const l = $derived(body.latest[k]!)}
      {const p = $derived(plot(body.series[k] ?? []))}
      <section class="card">
        <div class="card-head"><h2 class="title">{m.label}</h2><SourceBadge source={l.source} /></div>
        <p class="value num">{n(l.value, m.digits)}<small>{m.unit}</small></p>
        <p class="tiny faint">{shortDate(l.day)}{l.since ? ` · ${signed(l.delta ?? 0, m.digits)} seit ${shortDate(l.since)}` : ""}</p>
        {#if (body.series[k]?.length ?? 0) > 1}<Chart values={p.values} labels={p.labels} color="var(--c-hrv)" unit={m.unit} digits={m.digits} height={130} />{/if}
      </section>
    {/each}
  </div>
  <p class="tiny faint info">
    Körperfett lässt sich zu Hause nur schätzen: Waagen und die Umfangsformel (US Navy) liegen oft mehrere Prozentpunkte daneben. Vergleiche deshalb nur Werte derselben Methode und achte auf die Richtung.
  </p>
{/if}

{#if body.entries.length}
  <section class="card">
    <div class="card-head"><h2 class="title">Deine Einträge</h2><span class="tiny faint">{body.entries.length}</span></div>
    {#each all ? body.entries : body.entries.slice(0, 8) as e (e.id)}
      <div class="entry">
        <span class="grow"><strong class="small">{shortDate(e.day)}</strong><br /><span class="tiny muted">{summary(e)}{e.note ? ` · ${e.note}` : ""}</span></span>
        <button class="icon-btn" title="Ändern" aria-label={`Messung vom ${shortDate(e.day)} ändern`} onclick={() => (entry = e)}><Icon name="edit" size={16} /></button>
        <button class="icon-btn" title="Löschen" aria-label={`Messung vom ${shortDate(e.day)} löschen`} onclick={() => (doomed = e)}><Icon name="trash" size={16} /></button>
      </div>
    {/each}
    {#if body.entries.length > 8 && !all}<button class="btn btn-sm" onclick={() => (all = true)}>Alle anzeigen</button>{/if}
  </section>
{/if}

<EntryForm bind:entry onsaved={onchange} />

<Modal bind:open={() => doomed !== null, (o) => { if (!o) doomed = null; }} title="Messung löschen?">
  {#if doomed}<p class="muted small">{shortDate(doomed.day)}: {summary(doomed)}</p>{/if}
  {#snippet footer()}
    <button class="btn" onclick={() => (doomed = null)}>Abbrechen</button>
    <button class="btn btn-danger" onclick={remove} disabled={busy}>Löschen</button>
  {/snippet}
</Modal>

<style>
  .bar {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: var(--s-4);
  }
  .none {
    display: grid;
    justify-items: center;
    gap: 12px;
    padding: 48px 24px;
    text-align: center;
    margin-bottom: var(--s-4);
  }
  .none p {
    max-width: 480px;
  }
  .cards {
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr));
  }
  .cards .card-head {
    margin-bottom: 6px;
  }
  .value {
    font-size: 24px;
    font-weight: 650;
    letter-spacing: -0.02em;
  }
  .value small {
    margin-left: 4px;
    font-size: 13px;
    font-weight: 500;
    color: var(--text-3);
  }
  .info {
    margin: 14px 2px 20px;
  }
  .entry {
    display: flex;
    align-items: center;
    gap: 4px;
    padding: 9px 0;
    border-top: 1px solid var(--line);
  }
  .entry .grow {
    overflow-wrap: anywhere;
  }
</style>
