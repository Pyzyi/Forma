<script lang="ts">
  import { ApiError, post, put } from "../../api";
  import { app } from "../../app.svelte";
  import { FAT_METHODS, GIRTHS, exact, parseNumber } from "../../body";
  import { untrack } from "svelte";
  import type { BodyEntry, BodyMetric } from "../../types";
  import Modal from "../Modal.svelte";

  /** ``entry``: undefined closed, null new, otherwise the entry to change. */
  let { entry = $bindable(), onsaved }: { entry: BodyEntry | null | undefined; onsaved: () => void } = $props();

  const BASIC: { key: BodyMetric; label: string; unit: string }[] = [
    { key: "weight_kg", label: "Gewicht", unit: "kg" },
    { key: "muscle_mass_kg", label: "Muskelmasse", unit: "kg" },
    { key: "fat_percent", label: "Körperfett", unit: "%" },
  ];
  const PRESSURE: { key: BodyMetric; label: string; unit: string }[] = [
    { key: "systolic", label: "Oberer Wert", unit: "mmHg" },
    { key: "diastolic", label: "Unterer Wert", unit: "mmHg" },
    { key: "pulse", label: "Puls", unit: "/min" },
  ];
  const ALL = [...BASIC, ...PRESSURE, ...GIRTHS].map((f) => f.key);

  let day = $state("");
  let draft = $state<Partial<Record<BodyMetric, string>>>({});
  let method = $state<"scale" | "caliper" | "dexa">("scale");
  let note = $state("");
  let error = $state<string | null>(null);
  let busy = $state(false);

  $effect(() => {
    if (entry === undefined) return;
    const start = entry;
    day = start?.day ?? untrack(() => app.today); // midnight must not empty the form
    draft = Object.fromEntries(ALL.map((k) => [k, exact(start?.[k])]));
    method = start?.fat_method && start.fat_method !== "tape" ? start.fat_method : "scale";
    note = start?.note ?? "";
    error = null;
  });

  const openGirths = $derived(!!entry && GIRTHS.some((g) => entry?.[g.key] !== undefined));
  const openPressure = $derived(!!entry && (entry.systolic !== undefined || entry.pulse !== undefined));

  async function save(e: SubmitEvent) {
    e.preventDefault();
    const values: Partial<Record<BodyMetric, number>> = {};
    for (const key of ALL) {
      const v = parseNumber(draft[key] ?? "");
      if (Number.isNaN(v)) {
        error = `„${draft[key]}“ ist keine Zahl. Beispiel: 80,4`;
        return;
      }
      if (v !== null) values[key] = v;
    }
    busy = true;
    error = null;
    try {
      const body = { day, values, fat_method: values.fat_percent === undefined ? null : method, note: note || null };
      if (entry) await put(`/api/body/entries/${entry.id}`, body);
      else await post("/api/body/entries", body);
      app.toast("Messung gespeichert", "success");
      entry = undefined;
      onsaved();
    } catch (err) {
      error = err instanceof ApiError ? (err.fields.length ? "Bitte prüfe Datum und Werte." : err.message) : "Speichern fehlgeschlagen.";
    } finally {
      busy = false;
    }
  }
</script>

{#snippet field(f: { key: BodyMetric; label: string; unit?: string; how?: string })}
  <div class="field">
    <label for={`bm-${f.key}`}>{f.label}</label>
    <div class="input-suffix">
      <input id={`bm-${f.key}`} class="input num" inputmode="decimal" autocomplete="off" bind:value={draft[f.key]} aria-describedby={f.how ? `bh-${f.key}` : undefined} />
      <span>{f.unit ?? "cm"}</span>
    </div>
    {#if f.how}<p class="hint" id={`bh-${f.key}`}>{f.how}</p>{/if}
  </div>
{/snippet}

<Modal bind:open={() => entry !== undefined, (o) => { if (!o) entry = undefined; }} title={entry ? "Messung ändern" : "Messung eintragen"} wide>
  <form id="body-entry" onsubmit={save}>
    <p class="small muted lead">Trage nur ein, was du gemessen hast. Alles andere bleibt leer.</p>
    <div class="fields">
      <div class="field">
        <label for="bm-day">Datum</label>
        <input id="bm-day" class="input" type="date" required max={app.today} bind:value={day} />
      </div>
      {#each BASIC as f (f.key)}{@render field(f)}{/each}
      {#if draft.fat_percent?.trim()}
        <div class="field">
          <label for="bm-method">Körperfett gemessen mit</label>
          <select id="bm-method" class="select" bind:value={method}>
            <option value="scale">{FAT_METHODS.scale}</option>
            <option value="caliper">{FAT_METHODS.caliper}</option>
            <option value="dexa">{FAT_METHODS.dexa}</option>
          </select>
        </div>
      {/if}
    </div>
    <details open={openGirths}>
      <summary>Umfänge</summary>
      <p class="hint tip">Morgens vor dem Essen, Maßband waagerecht und anliegend, ohne einzuschnüren. Immer dieselbe Stelle, dann sind auch kleine Veränderungen aussagekräftig.</p>
      <div class="fields">{#each GIRTHS as f (f.key)}{@render field(f)}{/each}</div>
    </details>
    <details open={openPressure}>
      <summary>Blutdruck</summary>
      <p class="hint tip">Im Sitzen nach fünf Minuten Ruhe, Manschette auf Herzhöhe. Mehrere Messungen am selben Tag mittelt Forma.</p>
      <div class="fields">{#each PRESSURE as f (f.key)}{@render field(f)}{/each}</div>
    </details>
    <div class="field note">
      <label for="bm-note">Notiz (freiwillig)</label>
      <input id="bm-note" class="input" maxlength="200" bind:value={note} />
    </div>
    {#if error}<p class="error-text" role="alert">{error}</p>{/if}
  </form>
  {#snippet footer()}
    <button class="btn" type="button" onclick={() => (entry = undefined)}>Abbrechen</button>
    <button class="btn btn-primary" type="submit" form="body-entry" disabled={busy}>Speichern</button>
  {/snippet}
</Modal>

<style>
  .lead {
    margin-bottom: 16px;
  }
  .fields {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 210px), 1fr));
    gap: 14px 16px;
  }
  details {
    margin-top: 16px;
    border-top: 1px solid var(--line);
  }
  summary {
    min-height: 46px;
    display: flex;
    align-items: center;
    font-weight: 600;
    cursor: pointer;
    list-style: none;
  }
  summary::after {
    content: "+";
    margin-left: auto;
    font-size: 20px;
    font-weight: 400;
    color: var(--text-3);
  }
  details[open] summary::after {
    content: "–";
  }
  summary::-webkit-details-marker {
    display: none;
  }
  .tip {
    margin-bottom: 14px;
  }
  .note {
    margin-top: 16px;
    padding-top: 16px;
    border-top: 1px solid var(--line);
  }
  .error-text {
    margin-top: 14px;
  }
</style>
