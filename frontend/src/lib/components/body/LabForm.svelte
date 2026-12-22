<script lang="ts">
  import { tick } from "svelte";
  import { ApiError, api, get, post, put } from "../../api";
  import { app } from "../../app.svelte";
  import { exact, parseNumber } from "../../body";
  import { recipients } from "../../consent";
  import type { LabFound, LabRead, LabReport, LabValue, Settings } from "../../types";
  import Icon from "../Icon.svelte";
  import Spinner from "../Spinner.svelte";
  import Toggle from "../Toggle.svelte";

  let { report, read, file, cuts, oncancel, onsaved }: { report?: LabReport; read?: LabRead; file?: File; cuts?: string[]; oncancel: () => void; onsaved: () => void } = $props();

  type Row = { id: number; name: string; value: string; unit: string; low: string; high: string; hint: string | null };
  let nextId = 0;
  const row = (v?: LabValue | LabFound): Row => ({
    id: nextId++,
    name: v?.name ?? "",
    value: v ? `${v.comparator ?? ""}${exact(v.value)}` : "",
    unit: v?.unit ?? "",
    low: exact(v?.ref_low),
    high: exact(v?.ref_high),
    hint: v && "hint" in v ? v.hint : null,
  });

  // The form is created anew for every report, so the start values are read once.
  // svelte-ignore state_referenced_locally
  const start = { report, read };
  let day = $state(start.report?.day ?? start.read?.day ?? "");
  let note = $state(start.report?.note ?? "");
  const known = (start.report?.values ?? start.read?.values ?? []).map(row);
  let rows = $state<Row[]>(known.length ? known : [row()]);
  let lines = $state((start.read?.open_lines ?? []).map((text) => ({ text, on: false })));
  let keep = $state(false);
  let names = $state.raw<string[]>([]);
  let coach = $state.raw<{ ready: boolean; to: string } | null>(null);
  let error = $state<string | null>(null);
  let bad = $state<number | null>(null);
  let busy = $state(false);
  let asking = $state(false);

  get<{ names: string[] }>("/api/labs/markers").then((r) => (names = r.names)).catch(() => undefined);
  if (start.read?.open_lines.length) {
    Promise.all([get<{ configured: boolean; consent: boolean }>("/api/coach/status"), get<Settings>("/api/settings")])
      .then(([c, s]) => (coach = { ready: c.configured && c.consent, to: recipients(s.ai_only_mistral, s.ai_zdr) }))
      .catch(() => undefined);
  }

  const doubtful = $derived(rows.filter((r) => r.hint).length);
  const picked = $derived(lines.filter((l) => l.on));

  function openPdf() {
    if (!file) return;
    const url = URL.createObjectURL(file);
    window.open(url, "_blank", "noopener");
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  }

  async function ask() {
    asking = true;
    try {
      const sent = picked.map((l) => l.text);
      const { values } = await post<{ values: LabFound[] }>("/api/labs/assign", { lines: sent });
      const solved = new Set(values.map((v) => v.line));
      rows = [...rows.filter((r) => r.name.trim() || r.value.trim()), ...values.map(row)];
      lines = lines.filter((l) => !solved.has(l.text)).map((l) => ({ ...l, on: false }));
      app.toast(values.length ? `${values.length} ${values.length === 1 ? "Wert" : "Werte"} ergänzt, bitte prüfen` : "Die KI konnte keinen Wert zuordnen.", values.length ? "success" : "info");
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Die KI ist nicht erreichbar.", "error");
    } finally {
      asking = false;
    }
  }

  // Keyboard and screen reader users continue where something changed.
  let form: HTMLFormElement | undefined = $state();
  const heading = (node: HTMLElement) => node.focus({ preventScroll: true });
  async function remove(id: number) {
    const at = rows.findIndex((r) => r.id === id);
    rows = rows.filter((r) => r.id !== id);
    await tick();
    const names = form?.querySelectorAll<HTMLElement>(".vrow .name");
    (names?.[Math.min(at, names.length - 1)] ?? form?.querySelector<HTMLElement>(".add"))?.focus();
  }

  function collect(): LabValue[] | null {
    const out: LabValue[] = [];
    for (const r of rows) {
      const m = /^\s*([<>])?\s*(.*)$/.exec(r.value)!;
      if (!r.name.trim() && !m[2].trim()) continue;
      const [value, low, high] = [m[2], r.low, r.high].map(parseNumber);
      if (!r.name.trim() || value === null || [value, low, high].some(Number.isNaN)) {
        bad = r.id;
        error = !r.name.trim() ? "Bei einem Wert fehlt der Name." : value === null ? `${r.name}: Das Ergebnis fehlt.` : `${r.name}: Bitte nur Zahlen eintragen, zum Beispiel 5,8 oder <0,6. Tausender ohne Punkt: 1200 statt 1.200.`;
        return null;
      }
      out.push({ name: r.name.trim(), comparator: (m[1] as "<" | ">" | undefined) ?? null, value, unit: r.unit.trim(), ref_low: low, ref_high: high });
    }
    if (!out.length) error = "Trage mindestens einen Wert ein.";
    return out.length ? out : null;
  }

  async function save(e: SubmitEvent) {
    e.preventDefault();
    error = null;
    bad = null;
    const values = collect();
    if (!values) {
      await tick();
      form?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
      return;
    }
    busy = true;
    try {
      const body = { day, note: note || null, values };
      const { id } = report ? await put<{ id: string }>(`/api/labs/${report.id}`, body) : await post<{ id: string }>("/api/labs", body);
      if (file && keep) {
        try {
          await api("PUT", `/api/labs/${id}/file`, file);
        } catch {
          app.toast("Die Werte sind gespeichert, die PDF aber nicht.", "error");
        }
      }
      app.toast(values.length === 1 ? "1 Wert gespeichert" : `${values.length} Werte gespeichert`, "success");
      onsaved();
    } catch (err) {
      error = err instanceof ApiError ? (err.fields.length ? "Bitte prüfe Datum und Werte." : err.message) : "Speichern fehlgeschlagen.";
    } finally {
      busy = false;
    }
  }
</script>

<form class={["stack", { pictured: cuts }]} bind:this={form} onsubmit={save}>
  <section class="card">
    <div class="card-head head">
      <h2 class="title" tabindex="-1" {@attach heading}>{report ? "Befund ändern" : read ? `Bitte prüfen: ${read.values.length} ${read.values.length === 1 ? "Wert" : "Werte"} erkannt` : "Blutwerte eintragen"}</h2>
      <span class="row">
        {#if doubtful}<span class="tiny out">{doubtful} unsicher</span>{/if}
        {#if file}<button type="button" class="btn btn-sm" onclick={openPdf}><Icon name="arrowUpRight" size={14} />PDF zum Vergleichen öffnen</button>{/if}
      </span>
    </div>
    <p class="small muted">Gespeichert wird erst, wenn du bestätigst. Übernimm den Referenzbereich so, wie er auf deinem Befund steht; bei „bis 116“ bleibt „von“ leer.</p>
    {#if read?.truncated}<p class="small out">Der Befund ist sehr lang, Forma hat nur den Anfang übernommen.</p>{/if}
    {#if cuts}
      <p class="small gap"><strong>Vergleiche jede Zeile mit dem Bild.</strong> Auch bei zwei gleichen Lesungen kann eine Zahl falsch sein.</p>
      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
      <div class="cuts" tabindex="0" role="region" aria-label="Ausschnitt zum Vergleichen">{#each cuts as c, i (i)}<img src={c} alt={`Ausschnitt ${i + 1} deines Befunds`} />{/each}</div>
    {/if}
    <div class="meta">
      <div class="field"><label for="lab-day">Tag der Blutabnahme</label><input id="lab-day" class="input" type="date" required max={app.today} bind:value={day} /></div>
      <div class="field"><label for="lab-note">Notiz (freiwillig)</label><input id="lab-note" class="input" maxlength="200" placeholder="z. B. nüchtern, nach dem Urlaub" bind:value={note} /></div>
    </div>

    <datalist id="lab-names">{#each names as name (name)}<option value={name}></option>{/each}</datalist>
    <div class="vhead tiny faint" aria-hidden="true"><span>Wert</span><span>Ergebnis</span><span>Einheit</span><span>von</span><span>bis</span><span></span></div>
    {#each rows as r, i (r.id)}
      <div class={["vrow", { warn: r.hint, bad: bad === r.id }]} role="group" aria-label={r.name || `Zeile ${i + 1}`}>
        <input class="input name" list="lab-names" maxlength="80" placeholder="Name" aria-label="Name des Werts" aria-invalid={bad === r.id && !r.name.trim()} bind:value={r.name} />
        <input class="input num res" inputmode="text" autocomplete="off" placeholder="Ergebnis" aria-label="Ergebnis" aria-invalid={bad === r.id && !!r.name.trim()} bind:value={r.value} />
        <input class="input unit" maxlength="20" autocomplete="off" placeholder="Einheit" aria-label="Einheit" bind:value={r.unit} />
        <input class="input num low" inputmode="decimal" autocomplete="off" placeholder="von" aria-label="Referenzbereich von" bind:value={r.low} />
        <input class="input num high" inputmode="decimal" autocomplete="off" placeholder="bis" aria-label="Referenzbereich bis" bind:value={r.high} />
        <button type="button" class="icon-btn" title="Zeile entfernen" aria-label={`${r.name || "Zeile"} entfernen`} onclick={() => remove(r.id)}><Icon name="x" size={15} /></button>
        {#if r.hint}<span class="hint tiny out">{r.hint}, bitte prüfen</span>{/if}
      </div>
    {/each}
    <button type="button" class="btn btn-sm add" onclick={() => (rows = [...rows, row()])}><Icon name="plus" size={14} />Wert ergänzen</button>
  </section>

  {#if lines.length}
    <section class="card">
      <h2 class="title">{lines.length === 1 ? "1 Zeile" : `${lines.length} Zeilen`} nicht sicher erkannt</h2>
      <p class="small muted gap">Trage sie oben von Hand ein{coach?.ready ? " oder lass sie von der KI zuordnen" : ""}. Zeilen mit Namen, Adressen oder Datum versucht Forma vorher auszusortieren; sieh sie trotzdem kurz durch.</p>
      {#each lines as l (l.text)}
        <label class="open small">{#if coach?.ready}<input type="checkbox" bind:checked={l.on} />{/if}<span>{l.text}</span></label>
      {/each}
      {#if coach?.ready}
        <p class="tiny faint gap">Mit dem Klick willigst du ein, dass genau die angehakten Zeilen an {coach.to} gehen (Art. 9 DSGVO).{cuts ? "" : " Alles andere bleibt auf deinem Server."}</p>
        <button type="button" class="btn ask" onclick={ask} disabled={asking || !picked.length}>{#if asking}<Spinner size={14} />{:else}<Icon name="sparkle" size={16} />{/if}{picked.length ? `${picked.length} ${picked.length === 1 ? "Zeile" : "Zeilen"} von der KI zuordnen lassen` : "Zeilen für die KI auswählen"}</button>
      {/if}
    </section>
  {/if}

  {#if file}
    <section class="card"><Toggle bind:checked={keep} label="PDF verschlüsselt aufbewahren" hint="Aus: Forma behält nur die Werte. Die Datei selbst wird nirgends gespeichert." /></section>
  {/if}

  {#if error}<p class="error-text" role="alert">{error}</p>{/if}
  <div class="foot">
    <button type="button" class="btn" onclick={oncancel}>Abbrechen</button>
    <button class="btn btn-primary" disabled={busy}>{busy ? "Speichert …" : "Werte speichern"}</button>
  </div>
</form>

<style>
  .head {
    flex-wrap: wrap;
    margin-bottom: 8px;
  }
  .out {
    color: var(--warn-text);
    font-weight: 600;
  }
  .meta {
    display: grid;
    grid-template-columns: 200px minmax(0, 1fr);
    gap: 16px;
    margin: 18px 0;
  }
  .vhead,
  .vrow {
    display: grid;
    grid-template-columns: minmax(0, 2.2fr) minmax(0, 1fr) minmax(0, 1fr) minmax(0, 0.8fr) minmax(0, 0.8fr) 36px;
    gap: 8px;
    align-items: center;
  }
  .vhead {
    padding-bottom: 6px;
  }
  .vrow {
    padding: 7px 0;
    border-top: 1px solid var(--line);
  }
  .vrow .input {
    height: 38px;
    padding: 0 11px;
  }
  .warn .res {
    border-color: var(--c-activity);
  }
  .bad .input {
    border-color: var(--c-poor);
  }
  .cuts {
    position: sticky;
    top: 0;
    z-index: 2;
    max-height: 38vh;
    overflow: auto;
    border: 1px solid var(--line-strong);
    border-radius: 12px;
    background: var(--card);
  }
  .pictured .vrow :is(.input, .icon-btn) {
    scroll-margin-top: calc(38vh + 12px); /* not behind the picture */
  }
  .cuts img {
    display: block;
    width: 100%;
  }
  .hint {
    grid-column: 1 / -1;
  }
  .ask {
    height: auto;
    min-height: 40px;
    padding-block: 8px;
    white-space: normal;
  }
  h2:focus {
    outline: none;
  }
  .add {
    margin-top: 12px;
  }
  .gap {
    margin: 4px 0 12px;
  }
  .open {
    display: flex;
    align-items: baseline;
    gap: 10px;
    padding: 8px 0;
    border-top: 1px solid var(--line);
    overflow-wrap: anywhere;
  }
  .open + .gap {
    margin-top: 12px;
  }
  .foot {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
  }
  @media (max-width: 700px) {
    .cuts {
      max-height: 30vh;
    }
    .cuts img {
      width: 500px; /* readable; the rest is reached by swiping */
    }
    .meta {
      grid-template-columns: minmax(0, 1fr);
    }
    .vhead {
      display: none;
    }
    .vrow {
      grid-template-columns: repeat(2, minmax(0, 1fr)) 36px;
      padding: 12px 0;
    }
    .name {
      grid-column: 1 / 3;
    }
    .vrow .icon-btn {
      grid-row: 1;
      grid-column: 3;
    }
    .vrow .input {
      font-size: 16px;
      padding: 0 9px;
    }
    .res,
    .low {
      grid-column: 1;
    }
    .unit,
    .high {
      grid-column: 2;
    }
  }
</style>
