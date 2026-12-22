<script lang="ts">
  import { tick } from "svelte";
  import { ApiError, del, get, post } from "../../api";
  import { app } from "../../app.svelte";
  import { signed } from "../../body";
  import { dayTitle, n, shortDate } from "../../format";
  import { MACROS, energyShares } from "../../nutrition";
  import type { NutritionData, NutritionDay } from "../../types";
  import Chart from "../Chart.svelte";
  import Icon from "../Icon.svelte";
  import Modal from "../Modal.svelte";
  import Segmented from "../Segmented.svelte";
  import ShareConsent from "../ShareConsent.svelte";
  import Spinner from "../Spinner.svelte";

  const MAX_MB = 3;
  let range = $state(28);
  let data = $state.raw<NutritionData | null>(null);
  let error = $state<string | null>(null);
  let ask = $state(false);
  let answered = false;
  /** Shown inside the open dialog: a toast would lie behind it. */
  let problem = $state<string | null>(null);
  let opener = $state<HTMLElement | null>(null);
  let importing = $state(false);
  let help = $state(false);
  let removeOpen = $state(false);
  let picker = $state<HTMLInputElement | null>(null);

  let seq = 0;
  async function load() {
    const id = ++seq;
    try {
      const [d, coach] = await Promise.all([get<NutritionData>(`/api/nutrition?days=${range}`), get<{ ask_nutrition: boolean }>("/api/coach/status").catch(() => null)]);
      if (id !== seq) return;
      data = d;
      ask = !answered && (coach?.ask_nutrition ?? false);
      error = null;
    } catch (e) {
      if (id === seq) error = e instanceof ApiError ? e.message : "Daten konnten nicht geladen werden.";
    }
  }
  $effect(() => {
    void app.dataVersion;
    void range;
    load();
  });

  async function choose(files: FileList | null) {
    const file = files?.[0];
    if (!file) return;
    if (file.size > MAX_MB * 1024 * 1024) {
      if (picker) picker.value = "";
      problem = `Die Datei ist größer als ${MAX_MB} MB. Exportiere einen kürzeren Zeitraum.`;
      return;
    }
    importing = true;
    problem = null;
    try {
      const r = await post<{ days: number; first: string; last: string; skipped: number; kilojoule: boolean }>("/api/nutrition/import", new Blob([file], { type: "application/octet-stream" }));
      const left = r.skipped ? ` ${r.skipped} ${r.skipped === 1 ? "Zeile war" : "Zeilen waren"} nicht lesbar und ${r.skipped === 1 ? "fehlt" : "fehlen"}.` : "";
      app.toast(`${r.days} ${r.days === 1 ? "Tag" : "Tage"} importiert (${shortDate(r.first)} bis ${shortDate(r.last)}).${r.kilojoule ? " Kilojoule wurden in Kalorien umgerechnet." : ""}${left}`, r.skipped ? "info" : "success");
      importing = false;
      help = false;
      await load();
      await refocus();
    } catch (e) {
      const text = e instanceof ApiError ? e.message : "Die Datei konnte nicht gelesen werden.";
      if (help) problem = text;
      else app.toast(text, "error");
    } finally {
      importing = false;
      if (picker) picker.value = ""; // so the same file can be chosen again
    }
  }

  /** The element that had the focus may be gone or was disabled meanwhile. */
  async function refocus() {
    await tick();
    if (document.activeElement === document.body) opener?.focus({ preventScroll: true });
  }

  async function remove() {
    problem = null;
    try {
      await del("/api/nutrition");
      app.toast("Importierte Ernährungsdaten gelöscht", "success");
      removeOpen = false;
      await load();
      await refocus();
    } catch (e) {
      problem = e instanceof ApiError ? e.message : "Löschen fehlgeschlagen.";
    }
  }

  const has = $derived(data?.has_data ?? false);
  /** Macronutrients come from the import, which may end some days ago. */
  const macro = $derived(data?.week.macro_days ? { x: data.week, label: "Ø 7 Tage" } : data?.month.macro_days ? { x: data.month, label: "Ø 28 Tage" } : null);
  const energy = $derived(data?.week.days ? { x: data.week, label: "Ø 7 Tage" } : { x: data?.month, label: "Ø 28 Tage" });
  const shares = $derived(macro ? energyShares(macro.x) : []);
  const STATE = { ok: "", open: "läuft noch", partial: "unvollständig", excessive: "unplausibel hoch" };
  const leftOut = $derived(data?.recent.filter((d) => d.state === "partial" || d.state === "excessive").length ?? 0);
  const macros = (d: NutritionDay) => MACROS.map((m) => `${n(d[m.key])} g ${m.label}`).join(" · ");
</script>

{#snippet importer(primary: boolean)}
  <button bind:this={opener} class={["btn", { "btn-primary": primary }]} onclick={() => { problem = null; help = true; }} disabled={importing}>
    {#if importing}<Spinner size={14} />Wird gelesen …{:else}<Icon name="file" size={16} />MyFitnessPal importieren{/if}
  </button>
{/snippet}

<input bind:this={picker} type="file" accept=".zip,.csv,application/zip,text/csv" class="sr-only" tabindex="-1" aria-label="Export-Datei von MyFitnessPal auswählen" onchange={(e) => choose(e.currentTarget.files)} />

{#if error}<div class="card gap"><p class="error-text">{error}</p><button class="btn btn-sm retry" onclick={load}>Erneut versuchen</button></div>{/if}
{#if !data}
  {#if !error}<div class="skeleton sk"></div>{/if}
{:else if !has}
  <section class="card none">
    <Icon name="food" size={26} />
    <h2 class="title">Noch keine Ernährungsdaten</h2>
    <p class="muted small">
      Verbinde MyFitnessPal mit Garmin Connect, dann kommen deine gegessenen Kalorien mit jeder Synchronisation automatisch mit. Eiweiß, Kohlenhydrate und Fett gibt Garmin nicht weiter, die liest Forma aus der Export-Datei von MyFitnessPal.
    </p>
    {@render importer(true)}
  </section>
{:else}
  {const d = $derived(data)}
  <div class="bar">
    <Segmented
      label="Zeitraum"
      bind:value={range}
      options={[
        { value: 7, label: "7 T" },
        { value: 28, label: "28 T" },
        { value: 90, label: "90 T" },
        { value: 365, label: "1 J" },
      ]}
    />
    {@render importer(true)}
  </div>

  {#if ask}<ShareConsent what="nutrition" onanswer={() => { answered = true; ask = false; refocus(); }} />{/if}

  <div class="grid kpis">
    <section class="card">
      <p class="small muted">Heute gegessen</p>
      <p class="big num">{n(d.today.kcal)}<small>kcal</small></p>
      <p class="tiny faint">{d.today.goal ? `Ziel ${n(d.today.goal)} kcal` : d.today.kcal ? "bisher protokolliert" : "noch nichts protokolliert"}</p>
    </section>
    <section class="card">
      <p class="small muted">Gegessen, {energy.label}</p>
      <p class="big num">{n(energy.x?.kcal)}<small>kcal</small></p>
      <p class="tiny faint">
        {#if energy.x?.days}{energy.x.days} von {energy.x.of} Tagen{energy.x.balance !== null ? ` · ${signed(energy.x.balance, 0)} kcal zum Verbrauch` : ""}{:else}noch kein vollständiger Tag{/if}
      </p>
    </section>
    <section class="card">
      <p class="small muted">Eiweiß{macro ? `, ${macro.label}` : ""}</p>
      <p class="big num">{macro ? n(macro.x.protein_per_kg, 1) : "–"}<small>g/kg</small></p>
      <p class="tiny faint">{macro ? `${n(macro.x.protein_g)} g am Tag · Richtwert ${n(d.protein_range.low, 1)}–${n(d.protein_range.high, 1)}` : d.imported ? `letzter Import bis ${shortDate(d.imported.last)}` : "kommt mit dem Import"}</p>
    </section>
    <section class="card">
      <p class="small muted">Dein Kalorienbedarf</p>
      {#if d.need.value}
        <p class="big num">{n(d.need.value)}<small>± {n(d.need.margin)}</small></p>
        <p class="tiny faint">aus Essen und Gewicht, 28 Tage</p>
      {:else}
        <p class="big num">–<small>kcal</small></p>
        <p class="tiny faint">
          {#if d.need.reason === "logged"}{d.need.logged} von {d.need.logged_needed} nötigen Tagen protokolliert
          {:else if d.need.reason === "weighings"}{d.need.weighings < d.need.weighings_needed ? `${d.need.weighings} von ${d.need.weighings_needed} nötigen Wägungen` : "Wägungen liegen zu nah beieinander"}
          {:else if d.need.reason === "changing"}Ernährung gerade umgestellt, Wasser verfälscht noch das Gewicht
          {:else}Gewicht schwankt noch zu stark{/if}
        </p>
      {/if}
    </section>
  </div>

  <div class="grid two">
    <section class="card">
      <div class="card-head"><h2 class="title">Gegessen und verbraucht</h2><span class="tiny faint">Balken: gegessen · Strich: verbraucht (Garmin)</span></div>
      <Chart values={d.eaten} labels={d.days} kind="bar" color="var(--c-activity)" unit="kcal" height={220} dots={d.burned} dotsLabel="verbraucht" pale={d.states.map((s) => s !== "ok")} />
      {#if d.need.value}
        <p class="small muted note">
          In den letzten 28 Tagen hast du im Schnitt {n(d.need.eaten)} kcal gegessen, dein Gewicht hat sich um {signed(d.need.kg_week ?? 0, 2)} kg pro Woche verändert. Mit rund {n(d.need.value)} kcal am Tag würde es gleich bleiben. Isst du an Tagen ohne Eintrag mehr als sonst, liegt dein Bedarf höher.
        </p>
      {/if}
    </section>

    <section class="card">
      <div class="card-head"><h2 class="title">Makronährstoffe</h2>{#if macro}<span class="tiny faint">{macro.label}, {macro.x.macro_days} {macro.x.macro_days === 1 ? "Tag" : "Tage"}</span>{/if}</div>
      {#if macro}
        <div class="split" aria-hidden="true">{#each MACROS as m, i (m.key)}<span style:flex={shares[i] || 0.01} style:background={m.color}></span>{/each}</div>
        {#each MACROS as m, i (m.key)}
          <div class="line"><span class="small"><i style:background={m.color}></i>{m.label}</span><span class="small num"><strong>{n(macro.x[m.key])} g</strong> <span class="faint pct">{shares[i]} %</span></span></div>
        {/each}
        {#if macro.x.sugar_g !== null}<div class="line"><span class="small muted">Zucker</span><strong class="small num">{n(macro.x.sugar_g)} g</strong></div>{/if}
        {#if macro.x.fiber_g !== null}<div class="line"><span class="small muted">Ballaststoffe</span><strong class="small num">{n(macro.x.fiber_g)} g</strong></div>{/if}
        <p class="tiny faint note">Prozent der Energie aus Eiweiß, Kohlenhydraten und Fett.</p>
      {:else}
        <p class="small muted">Garmin liefert nur die Kalorien. {d.imported ? `Dein letzter Import reicht nur bis zum ${shortDate(d.imported.last)} und ist damit zu alt.` : ""} Importiere einen aktuellen Export aus MyFitnessPal, dann siehst du hier Eiweiß, Kohlenhydrate und Fett.</p>
      {/if}
    </section>
  </div>

  {#if d.protein.some((v) => v !== null)}
    <section class="card gap">
      <div class="card-head"><h2 class="title">Eiweiß pro Tag</h2>{#if d.weight_kg}<span class="tiny faint">Fläche: Richtwert für {n(d.weight_kg, 1)} kg und deine Ziele</span>{/if}</div>
      <Chart values={d.protein} labels={d.days} color="var(--c-load)" unit="g" height={170} zeroBased band={d.weight_kg ? [d.protein_range.low * d.weight_kg, d.protein_range.high * d.weight_kg] : null} />
    </section>
  {/if}

  <section class="card gap">
    <div class="card-head"><h2 class="title">Letzte Tage</h2>{#if leftOut}<span class="tiny faint">{leftOut} nicht im Durchschnitt</span>{/if}</div>
    {#each d.recent as x (x.day)}
      {#snippet head()}
        <span class="when"><strong class="small">{dayTitle(x.day, app.today)}</strong><span class="tiny faint">{x.source === "import" ? "MyFitnessPal" : "Garmin"}{STATE[x.state] ? ` · ${STATE[x.state]}` : ""}</span></span>
        <strong class="small num">{n(x.kcal)} kcal</strong>
      {/snippet}
      {#if x.meals.length}
        <details>
          <summary>{@render head()}<Icon name="chevronRight" size={15} /></summary>
          <p class="tiny muted macros">{macros(x)}</p>
          {#each x.meals as m (m.name)}<div class="meal small"><span>{m.name}</span><span class="num muted">{n(m.kcal)} kcal · {n(m.protein_g)} g Eiweiß</span></div>{/each}
        </details>
      {:else}
        <div class="day">{@render head()}<span class="spacer"></span></div>
      {/if}
    {:else}
      <p class="small muted">In den letzten vier Wochen gibt es keine Einträge.</p>
    {/each}
    <p class="tiny faint note">Ein Ernährungstagebuch erfasst fast immer etwas weniger, als man isst. Tage mit weniger als der Hälfte oder mehr als dem Zweieinhalbfachen deiner üblichen Menge zählen nicht in die Durchschnitte.</p>
  </section>

  {#if d.imported}
    <section class="card gap imported">
      <span class="small"><strong>MyFitnessPal-Import</strong><br /><span class="muted">{n(d.imported.days)} {d.imported.days === 1 ? "Tag" : "Tage"}, {shortDate(d.imported.first)} bis {shortDate(d.imported.last)}</span></span>
      <button class="btn btn-sm" onclick={() => { problem = null; removeOpen = true; }}><Icon name="trash" size={15} />Import löschen</button>
    </section>
  {/if}
{/if}

<Modal bind:open={help} title="MyFitnessPal importieren">
  <ol class="small">
    <li>Öffne myfitnesspal.com im Browser und melde dich an.</li>
    <li>Wähle unter „Berichte“ (Reports) „Daten exportieren“ (Export Data) und den Zeitraum.</li>
    <li>Du bekommst eine ZIP-Datei per E-Mail. Wähle sie hier unverändert aus.</li>
  </ol>
  <p class="muted small">Forma speichert Kalorien, Eiweiß, Kohlenhydrate, Fett, Ballaststoffe und Zucker je Mahlzeit, verschlüsselt auf deinem Server. Notizen werden nicht übernommen. Tage aus demselben Zeitraum werden ersetzt, nichts zählt doppelt.</p>
  {#if problem}<p class="error-text small problem" role="alert">{problem}</p>{/if}
  {#snippet footer()}
    <button class="btn" onclick={() => (help = false)}>{importing ? "Im Hintergrund weiter" : "Abbrechen"}</button>
    <button class="btn btn-primary" onclick={() => picker?.click()} disabled={importing}>{#if importing}<Spinner size={14} />{/if}Datei auswählen</button>
  {/snippet}
</Modal>

<Modal bind:open={removeOpen} title="Import löschen?">
  <p class="muted small">Alle Mahlzeiten und Makronährstoffe aus MyFitnessPal werden gelöscht. Die Kalorien von Garmin bleiben.</p>
  {#if problem}<p class="error-text small problem" role="alert">{problem}</p>{/if}
  {#snippet footer()}
    <button class="btn" onclick={() => (removeOpen = false)}>Abbrechen</button>
    <button class="btn btn-danger" onclick={remove}>Löschen</button>
  {/snippet}
</Modal>

<style>
  .sk {
    height: 420px;
  }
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
  }
  .none p {
    max-width: 520px;
    margin-bottom: 6px;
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
  .card-head {
    flex-wrap: wrap;
    gap: 2px 12px;
  }
  .gap {
    margin-top: var(--s-4);
  }
  .retry,
  .problem {
    margin-top: 12px;
  }
  .note {
    margin-top: 14px;
  }
  .split {
    display: flex;
    gap: 2px;
    height: 12px;
    border-radius: 6px;
    overflow: hidden;
    margin-bottom: 8px;
  }
  .line {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    padding: 9px 0;
  }
  .line + .line {
    border-top: 1px solid var(--line);
  }
  .line i {
    display: inline-block;
    width: 9px;
    height: 9px;
    border-radius: 3px;
    margin-right: 10px;
  }
  .pct {
    display: inline-block;
    width: 40px;
    text-align: right;
  }
  details,
  .day {
    border-top: 1px solid var(--line);
  }
  summary,
  .day {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 0;
  }
  summary {
    cursor: pointer;
    list-style: none;
  }
  summary::-webkit-details-marker {
    display: none;
  }
  summary :global(svg) {
    color: var(--text-3);
    transition: transform 0.2s var(--ease);
  }
  details[open] summary :global(svg) {
    transform: rotate(90deg);
  }
  .spacer {
    width: 15px;
  }
  .when {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
  }
  .macros {
    padding-bottom: 4px;
  }
  .meal {
    display: flex;
    justify-content: space-between;
    gap: 14px;
    padding: 5px 0;
    overflow-wrap: anywhere;
  }
  .meal:last-child {
    padding-bottom: 14px;
  }
  .meal .num {
    text-align: right;
    flex: none;
  }
  .imported {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  ol {
    margin: 0 0 14px;
    padding-left: 20px;
    display: grid;
    gap: 6px;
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
