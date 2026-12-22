<script lang="ts">
  import { innerWidth } from "svelte/reactivity/window";
  import { ApiError, del, download, post } from "../../api";
  import { app } from "../../app.svelte";
  import { exact, perDay } from "../../body";
  import { shortDate } from "../../format";
  import { MAX_PAGES, type Page, openAll, openScan } from "../../scan";
  import type { LabData, LabItem, LabPoint, LabRead, LabReport } from "../../types";
  import Chart from "../Chart.svelte";
  import Icon from "../Icon.svelte";
  import Modal from "../Modal.svelte";
  import Spinner from "../Spinner.svelte";
  import LabForm from "./LabForm.svelte";
  import ScanPages from "./ScanPages.svelte";
  import RangeBar from "./RangeBar.svelte";

  let { labs, onchange }: { labs: LabData; onchange: () => void } = $props();

  const MAX_MB = 8;
  /** What the form starts with; null while the overview is shown. */
  let form = $state.raw<{ report?: LabReport; read?: LabRead; file?: File; cuts?: string[] } | null>(null);
  /** Pages of a scan or photo, waiting for the frame around the table. */
  let scan = $state.raw<{ pages: Page[]; file?: File; truncated?: boolean } | null>(null);
  const inner = $derived(form !== null || scan !== null);
  let reading = $state(false);
  let picker = $state<HTMLInputElement | null>(null);
  let doomed = $state.raw<LabReport | null>(null);
  let gone = false;
  $effect(() => () => void (gone = true));
  let busy = $state(false);
  let chosen = $state<string | null>(null);

  // Form and overview replace each other: always start at the top.
  let upload = $state<HTMLButtonElement | null>(null);
  let wasForm = false;
  $effect(() => {
    void [form, scan];
    window.scrollTo(0, 0);
    if (!inner && wasForm) upload?.focus({ preventScroll: true });
    wasForm = inner;
  });

  const items = $derived(labs.groups.flatMap((g) => g.items));
  const out = (p: LabPoint) => p.status === "low" || p.status === "high";
  const outside = $derived(items.filter((i) => out(i.history.at(-1)!)));
  const newest = $derived(labs.reports[0]);
  const wide = $derived((innerWidth.current ?? 1200) > 1000);
  // On a wide screen something is always selected: preferably a value with a history.
  const selected = $derived(items.find((i) => i.key === chosen) ?? (wide ? ([...items].sort((a, b) => b.history.length - a.history.length)[0] ?? null) : null));

  async function choose(files: FileList | null) {
    const all = [...(files ?? [])];
    if (!all.length) return;
    const pdf = all.find((f) => f.type === "application/pdf" || /\.pdf$/i.test(f.name));
    if (picker) picker.value = ""; // so the same file can be chosen again
    if (pdf) {
      if (all.length > 1) app.toast("Forma liest eine PDF auf einmal, die übrigen Dateien fehlen.", "info");
      return read(pdf);
    }
    reading = true;
    try {
      const { pages, problem } = await openAll(all, MAX_PAGES);
      if (gone) return pages.forEach((p) => p.picture.close());
      if (problem) app.toast(problem, "error");
      if (pages.length) scan = { pages };
    } finally {
      reading = false;
    }
  }

  async function read(file: File) {
    if (file.size > MAX_MB * 1024 * 1024) return app.toast(`Die Datei ist größer als ${MAX_MB} MB.`, "error");
    reading = true;
    try {
      const pdf = new File([file], "befund.pdf", { type: "application/pdf" });
      const found = await post<LabRead>("/api/labs/read", pdf);
      if (found.scans.length) {
        const pages: Page[] = [];
        for (const s of found.scans.slice(0, MAX_PAGES)) {
          const page = await openScan(s).catch(() => null);
          if (page) pages.push(page);
        }
        if (!pages.length) return app.toast("Die Bilder in dieser PDF kann dein Browser nicht anzeigen. Fotografiere den Befund stattdessen.", "error");
        if (gone) return pages.forEach((p) => p.picture.close());
        scan = { pages, file: pdf, truncated: found.truncated || pages.length < found.scans.length };
        return;
      }
      if (!found.values.length && !found.open_lines.length) app.toast("In dieser PDF hat Forma keine Laborwerte erkannt. Du kannst sie von Hand eintragen.", "error");
      form = { read: found, file: pdf };
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Die Datei konnte nicht gelesen werden.", "error");
    } finally {
      reading = false;
    }
  }

  async function remove() {
    if (!doomed) return;
    busy = true;
    try {
      await del(`/api/labs/${doomed.id}`);
      app.toast("Befund gelöscht", "success");
      doomed = null;
      onchange();
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Löschen fehlgeschlagen.", "error");
    } finally {
      busy = false;
    }
  }

  async function save(r: LabReport) {
    try {
      await download(`/api/labs/${r.id}/file`, undefined, "befund.pdf");
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Herunterladen fehlgeschlagen.", "error");
    }
  }

  const position = (p: LabPoint) => (p.status === "low" ? "unter dem Referenzbereich" : p.status === "high" ? "über dem Referenzbereich" : p.status === "in" ? "im Referenzbereich" : "ohne Vergleich");
  const reference = (p: LabPoint) =>
    p.ref_low !== null && p.ref_high !== null ? `${exact(p.ref_low)}–${exact(p.ref_high)}` : p.ref_high !== null ? `bis ${exact(p.ref_high)}` : p.ref_low !== null ? `ab ${exact(p.ref_low)}` : "–";
  const digits = (i: LabItem) => Math.min(3, Math.max(...i.history.map((h) => (String(h.value).split(".")[1] ?? "").length)));
  const curve = (i: LabItem) => perDay(i.history.map((h) => [h.day, h.value]), i.history[0].day, i.history.at(-1)!.day);
</script>

{#snippet detail(i: LabItem)}
  {const last = $derived(i.history.at(-1)!)}
  {const c = $derived(curve(i))}
  {#if i.about}<p class="small muted about">{i.about}</p>{/if}
  {#if i.history.length > 1}
    <Chart values={c.values} labels={c.labels} color="var(--c-hrv)" unit={i.unit} digits={digits(i)} height={170} band={last.ref_low !== null && last.ref_high !== null ? [last.ref_low, last.ref_high] : null} />
  {/if}
  <table>
    <thead><tr><th>Datum</th><th class="r">Ergebnis</th><th class="r">Referenzbereich</th></tr></thead>
    <tbody>
      {#each [...i.history].reverse() as h (h.report_id)}
        <tr><td>{shortDate(h.day)}</td><td class={["r num", { out: out(h) }]}>{h.comparator ?? ""} {exact(h.value)}</td><td class="r num muted">{reference(h)}</td></tr>
      {/each}
    </tbody>
  </table>
  <p class="tiny faint foot">In {i.unit || "der Einheit des Labors"}. Verschiedene Labore messen leicht unterschiedlich, kleine Sprünge sind normal.</p>
{/snippet}

{#if scan}
  <ScanPages pages={scan.pages} truncated={scan.truncated} oncancel={() => (scan = null)} onread={(read, cuts) => { form = { read, cuts, file: scan?.file }; scan = null; }} />
{:else if form}
  {#key form}<LabForm {...form} oncancel={() => (form = null)} onsaved={() => { form = null; onchange(); }} />{/key}
{:else}
  <div class="bar">
    <p class="small muted grow">Digitale PDFs liest Forma auf deinem Server aus. Bei Fotos und Scans liest die KI nur den Ausschnitt, den du auswählst.</p>
    <input bind:this={picker} type="file" accept="application/pdf,.pdf,image/*" multiple class="sr-only" tabindex="-1" aria-label="Laborbefund als PDF oder Foto auswählen" onchange={(e) => choose(e.currentTarget.files)} />
    <button class="btn" onclick={() => (form = {})} disabled={reading}>Von Hand eintragen</button>
    <button bind:this={upload} class="btn btn-primary" onclick={() => picker?.click()} disabled={reading}>
      {#if reading}<Spinner size={14} />Wird gelesen …{:else}<Icon name="file" size={16} />Befund hochladen{/if}
    </button>
  </div>

  {#if !newest}
    <section class="card none">
      <Icon name="drop" size={26} />
      <h2 class="title">Noch keine Blutwerte</h2>
      <p class="muted small">Lade den Befund deines Labors als PDF oder Foto hoch. Forma erkennt Werte, Einheiten und den Referenzbereich, und du prüfst alles vor dem Speichern.</p>
    </section>
  {:else}
    <div class="grid kpis">
      <section class="card"><p class="small muted">Letzter Befund</p><p class="big">{shortDate(newest.day)}</p><p class="tiny faint">{newest.values.length} {newest.values.length === 1 ? "Wert" : "Werte"}</p></section>
      <section class="card"><p class="small muted">Außerhalb des Referenzbereichs</p><p class="big num">{outside.length}</p><p class="tiny faint clip">{outside.map((i) => i.name).join(", ") || "Alle Werte liegen im Referenzbereich"}</p></section>
      <section class="card"><p class="small muted">Verlauf</p><p class="big num">{labs.reports.length}</p><p class="tiny faint">{labs.reports.length === 1 ? "Befund" : `Befunde seit ${shortDate(labs.reports.at(-1)!.day)}`}</p></section>
    </div>

    <div class="grid two">
      <section class="card">
        {#each labs.groups as g (g.id)}
          <h2 class="title group">{g.label}</h2>
          {#each g.items as i (i.key)}
            {const p = $derived(i.history.at(-1)!)}
            <button class={["item", { on: selected?.key === i.key }]} aria-expanded={selected?.key === i.key} onclick={() => (chosen = !wide && chosen === i.key ? null : i.key)}>
              <span class="name"><span>{i.name}</span><span class={["tiny", out(p) ? "out" : "faint"]}>{position(p)}{p.day !== newest.day ? ` · ${shortDate(p.day)}` : ""}</span></span>
              <RangeBar point={p} />
              <span class="res num">{p.comparator ?? ""} {exact(p.value)} <span class="tiny faint">{i.unit}</span></span>
            </button>
            {#if !wide && selected?.key === i.key}<div class="inline">{@render detail(i)}</div>{/if}
          {/each}
        {/each}
      </section>
      {#if wide && selected}
        <section class="card side">
          <h2 class="title">{selected.name}</h2>
          {#key selected.key}{@render detail(selected)}{/key}
        </section>
      {/if}
    </div>

    <section class="card reports">
      <div class="card-head"><h2 class="title">Deine Befunde</h2></div>
      {#each labs.reports as r (r.id)}
        <div class="report">
          <span class="grow"><strong class="small">{shortDate(r.day)}</strong><br /><span class="tiny muted">{r.values.length} {r.values.length === 1 ? "Wert" : "Werte"}{r.note ? ` · ${r.note}` : ""}</span></span>
          {#if r.file_size}<button class="icon-btn" title="PDF herunterladen" aria-label={`PDF vom ${shortDate(r.day)} herunterladen`} onclick={() => save(r)}><Icon name="download" size={16} /></button>{/if}
          <button class="icon-btn" title="Ändern" aria-label={`Befund vom ${shortDate(r.day)} ändern`} disabled={reading} onclick={() => (form = { report: r })}><Icon name="edit" size={16} /></button>
          <button class="icon-btn" title="Löschen" aria-label={`Befund vom ${shortDate(r.day)} löschen`} onclick={() => (doomed = r)}><Icon name="trash" size={16} /></button>
        </div>
      {/each}
    </section>
  {/if}
  <p class="tiny faint info">
    Der schattierte Bereich ist der Referenzbereich deines Labors. Ein Wert außerhalb ist noch keine Krankheit, ein Wert innerhalb keine Entwarnung. Forma stellt keine Diagnosen; besprich Auffälligkeiten bitte ärztlich.
  </p>
{/if}

<Modal bind:open={() => doomed !== null, (o) => { if (!o) doomed = null; }} title="Befund löschen?">
  {#if doomed}<p class="muted small">Der Befund vom {shortDate(doomed.day)} mit {doomed.values.length} {doomed.values.length === 1 ? "Wert" : "Werten"}{doomed.file_size ? " und die gespeicherte PDF" : ""} wird endgültig gelöscht.</p>{/if}
  {#snippet footer()}
    <button class="btn" onclick={() => (doomed = null)}>Abbrechen</button>
    <button class="btn btn-danger" onclick={remove} disabled={busy}>Löschen</button>
  {/snippet}
</Modal>

<style>
  .bar {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
    margin-bottom: var(--s-4);
  }
  .bar .grow {
    flex: 1 1 280px;
  }
  .none {
    display: grid;
    justify-items: center;
    gap: 12px;
    padding: 48px 24px;
    text-align: center;
  }
  .none p {
    max-width: 480px;
  }
  .kpis {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    margin-bottom: var(--s-4);
  }
  .big {
    font-size: 26px;
    font-weight: 650;
    letter-spacing: -0.02em;
    margin: 2px 0;
  }
  .clip {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .two {
    grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr);
    align-items: start;
  }
  .group {
    margin: 22px 0 6px;
  }
  .group:first-child {
    margin-top: 0;
  }
  .item {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(90px, 190px) 128px;
    align-items: center;
    gap: 16px;
    width: calc(100% + 20px);
    margin-inline: -10px;
    padding: 10px;
    border: 0;
    border-top: 1px solid var(--line);
    background: transparent;
    text-align: left;
    cursor: pointer;
  }
  .item:hover,
  .item.on {
    background: var(--fill);
    border-radius: var(--r-sm);
  }
  .name {
    display: flex;
    flex-direction: column;
    font-size: 14.5px;
    overflow-wrap: anywhere;
  }
  .res {
    overflow-wrap: anywhere;
    text-align: right;
    font-weight: 650;
  }
  .out {
    color: var(--warn-text);
    font-weight: 600;
  }
  .side {
    overflow-wrap: anywhere;
    position: sticky;
    top: 20px;
  }
  .about {
    margin: 4px 0 14px;
  }
  .inline {
    padding: 6px 0 18px;
  }
  table {
    width: 100%;
    margin-top: 10px;
    border-collapse: collapse;
    font-size: 13.5px;
  }
  th {
    padding: 6px 0;
    text-align: left;
    font-size: 11.5px;
    font-weight: 600;
    color: var(--text-3);
  }
  td {
    padding: 8px 0;
    border-top: 1px solid var(--line);
  }
  .r {
    text-align: right;
  }
  .foot {
    margin-top: 10px;
  }
  .reports {
    margin-top: var(--s-4);
  }
  .report {
    display: flex;
    align-items: center;
    gap: 4px;
    padding: 9px 0;
    border-top: 1px solid var(--line);
  }
  .report .grow {
    overflow-wrap: anywhere;
  }
  .info {
    margin: 16px 2px 0;
  }
  @media (max-width: 1000px) {
    .two {
      grid-template-columns: minmax(0, 1fr);
    }
  }
  @media (max-width: 640px) {
    .kpis {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .kpis .card {
      padding: 16px;
    }
    .kpis .card:last-child {
      display: none;
    }
    .big {
      font-size: 22px;
    }
    .item {
      grid-template-columns: minmax(0, 1fr) minmax(0, max-content);
      gap: 10px 14px;
    }
    .item :global(.bar) {
      grid-row: 2;
      grid-column: 1 / -1;
      margin-bottom: 6px;
    }
  }
</style>
