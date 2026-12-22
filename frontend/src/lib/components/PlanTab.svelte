<script lang="ts">
  import ErrorCard from "./ErrorCard.svelte";
  import { tick } from "svelte";
  import { ApiError, del, get, put } from "../api";
  import { app } from "../app.svelte";
  import { WEEKDAYS, whenLabel } from "../plan";
  import { link } from "../router.svelte";
  import type { Plan, PlanData } from "../types";
  import ExerciseList from "./ExerciseList.svelte";
  import Icon from "./Icon.svelte";
  import Modal from "./Modal.svelte";
  import ShareConsent from "./ShareConsent.svelte";
  import PlanEditor from "./PlanEditor.svelte";

  let data = $state.raw<PlanData | null>(null);
  let askConsent = $state(false);
  let answered = false;
  let error = $state<string | null>(null);
  /** The plan the editor starts from; undefined while it is closed. */
  let editing = $state.raw<Plan | null | undefined>(undefined);
  let busy = $state(false);
  let removeOpen = $state(false);

  // Keyboard and screen reader users continue where the editor was.
  let editButton = $state<HTMLButtonElement | null>(null);
  async function close() {
    if (editing === undefined) return;
    editing = undefined;
    await tick();
    editButton?.focus({ preventScroll: true });
  }

  let seq = 0;
  async function load() {
    const id = ++seq;
    try {
      const [plan, coach] = await Promise.all([get<PlanData>("/api/training/plan"), get<{ ask_plan: boolean }>("/api/coach/status").catch(() => null)]);
      if (id !== seq) return; // a save or a newer request was faster
      data = plan;
      askConsent = !answered && (coach?.ask_plan ?? false);
      error = null;
    } catch (e) {
      if (id === seq) error = e instanceof ApiError ? e.message : "Der Plan konnte nicht geladen werden.";
    }
  }
  $effect(() => {
    void app.dataVersion;
    load();
  });

  async function change(request: () => Promise<PlanData>, done: string) {
    busy = true;
    try {
      data = await request();
      close();
      removeOpen = false;
      app.toast(done, "success");
      await load(); // also whether the coach may know the plan
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Speichern fehlgeschlagen.", "error");
    } finally {
      busy = false;
    }
  }
  const save = (plan: Plan) => change(() => put<PlanData>("/api/training/plan", plan.kind === "week" ? { kind: "week", week: plan.week } : { kind: "sequence", sequence: plan.sequence }), "Plan gespeichert");
  const remove = () => change(() => del<PlanData>("/api/training/plan"), "Plan gelöscht");

  const today = $derived((new Date(app.clock).getDay() + 6) % 7);
  const titles = $derived(new Map(data?.routines.map((r) => [r.id, r.title])));
  const ids = (p: Plan) => (p.kind === "week" ? p.week : p.sequence);
  const missing = $derived(data?.plan ? ids(data.plan).some((id) => id && !titles.has(id)) : false);
  const next = $derived(data?.next?.planned ? data.next : null);
</script>

{#snippet outline(plan: Plan, active: number | null)}
  {#if plan.kind === "week"}
    <ol class="week">
      {#each WEEKDAYS as day, i (day)}
        {const id = $derived(plan.week[i])}
        <li class={{ today: active !== null && i === today, rest: !id }}>
          <span class="tiny faint">{day.slice(0, 2)}</span>
          <span class="cell">{id ? (titles.get(id) ?? "Nicht mehr in Hevy") : "Ruhetag"}</span>
        </li>
      {/each}
    </ol>
  {:else}
    <ol class="order">
      {#each plan.sequence as id, i (i)}
        <li class={{ today: i === active }}><span class="tiny faint num">{i + 1}</span>{titles.get(id) ?? "Nicht mehr in Hevy"}</li>
      {/each}
    </ol>
  {/if}
{/snippet}

{#if error && !data}
  <ErrorCard message={error} />
{:else if !data}
  <div class="skeleton sk"></div>
{:else if !data.routines.length}
  <section class="card none">
    <Icon name="training" size={26} />
    <h2 class="title">Noch keine Routinen</h2>
    {#if !data.hevy}
      <p class="muted small">Forma holt deine Routinen aus Hevy. Verbinde dafür Hevy in den Einstellungen.</p>
      <a class="btn btn-primary" href="/settings?tab=connections" {@attach link}>Hevy verbinden</a>
    {:else if data.error}
      <p class="muted small">Die Routinen konnten nicht geladen werden: {data.error} Forma versucht es bei der nächsten Synchronisation erneut.</p>
    {:else if !data.synced_at}
      <p class="muted small">Deine Routinen kommen mit der nächsten Synchronisation.</p>
      <button class="btn btn-primary" onclick={() => app.startSync()} disabled={app.sync?.running}>Jetzt synchronisieren</button>
    {:else}
      <p class="muted small">In Hevy sind keine Routinen angelegt. Lege dort welche an, dann kannst du sie hier zu einem Plan zusammenstellen.</p>
    {/if}
  </section>
{:else}
  <div class="stack">
    {#if askConsent && editing === undefined}<ShareConsent what="plan" onanswer={() => { answered = true; askConsent = false; }} />{/if}

    {#if editing !== undefined}
      <PlanEditor start={editing} routines={data.routines} {busy} onsave={save} oncancel={close} />
    {:else if data.plan}
      {#if missing}
        <p class="card notice small" role="status"><Icon name="alert" size={16} /> Eine Routine deines Plans gibt es in Hevy nicht mehr. Bearbeite den Plan und wähle eine andere.</p>
      {/if}
      {#if next?.done_today.length}
        <p class="card notice small"><Icon name="check" size={16} /> Heute erledigt: {next.done_today.join(", ")}</p>
      {/if}
      {#if next?.upcoming.length}
        <div class="grid two">
          {#each next.upcoming as u, i (i)}
            <section class="card">
              <p class="eyebrow">{u.date || !i ? whenLabel(u.date, app.clock) : "Danach"}</p>
              <h2 class="up-title">{u.title}</h2>
              <ExerciseList exercises={u.exercises} />
            </section>
          {/each}
        </div>
      {/if}
      <section class="card">
        <div class="card-head plan-head">
          <span class="title">{data.plan.kind === "week" ? "Deine Trainingswoche" : "Deine Reihenfolge"}</span>
          <span class="row">
            <button class="btn btn-sm" bind:this={editButton} onclick={() => (editing = data?.plan ?? null)}>Bearbeiten</button>
            <button class="icon-btn" title="Plan löschen" aria-label="Plan löschen" onclick={() => (removeOpen = true)}><Icon name="trash" size={16} /></button>
          </span>
        </div>
        {@render outline(data.plan, next?.upcoming[0]?.place ?? -1)}
      </section>
    {:else if data.suggestion}
      {const suggestion = $derived(data.suggestion)}
      <section class="card">
        <div class="card-head"><span class="title">Vorschlag für deinen Plan</span></div>
        <p class="muted small lead">
          {#if !suggestion.clear}Diese Routinen nutzt du gerade, ein festes Muster ist aber noch nicht zu erkennen. Passe die Reihenfolge am besten an.
          {:else if suggestion.kind === "week"}Du trainierst in den letzten Wochen meist an festen Tagen.
          {:else}Du trainierst deine Routinen in einer festen Reihenfolge, unabhängig vom Wochentag.{/if}
        </p>
        {@render outline(suggestion, null)}
        <div class="buttons">
          <button class="btn" bind:this={editButton} onclick={() => (editing = suggestion)} disabled={busy}>Anpassen</button>
          <button class="btn btn-primary" onclick={() => save(suggestion)} disabled={busy}>Übernehmen</button>
        </div>
      </section>
    {:else}
      <section class="card">
        <div class="card-head"><span class="title">Lege deinen Trainingsplan fest</span></div>
        <p class="muted small lead">Ordne deine Routinen festen Wochentagen oder einer Reihenfolge zu. Forma zeigt dir dann die nächste Einheit mit deinen letzten Gewichten.</p>
        <div class="buttons"><button class="btn btn-primary" bind:this={editButton} onclick={() => (editing = null)}>Plan anlegen</button></div>
      </section>
    {/if}

    {#if editing === undefined}
      <section class="card">
        <div class="card-head"><span class="title">Routinen aus Hevy</span><span class="tiny faint">{data.routines.length}</span></div>
        {#if data.error}<p class="tiny faint">Die letzte Aktualisierung hat nicht geklappt: {data.error}</p>{/if}
        {#each data.routines as r (r.id)}
          <details>
            <summary><span class="grow">{r.title}<span class="tiny faint meta">{r.folder ? `${r.folder} · ` : ""}{r.exercises.length} {r.exercises.length === 1 ? "Übung" : "Übungen"}</span></span><Icon name="chevronRight" size={15} /></summary>
            <ul>
              {#each r.exercises as ex, i (i)}
                <li class="small"><span>{ex.title}</span><span class="faint num">{ex.sets.filter((s) => s.type !== "warmup").length} ×</span></li>
              {:else}<li class="small muted">Keine Übungen</li>{/each}
            </ul>
          </details>
        {/each}
        <p class="tiny faint foot">Forma liest deine Routinen nur. Ändern kannst du sie in der Hevy-App.</p>
      </section>
    {/if}
  </div>
{/if}

<Modal bind:open={removeOpen} title="Plan löschen?">
  <p class="muted small">Deine Routinen und Trainings bleiben erhalten. Du kannst jederzeit einen neuen Plan anlegen.</p>
  {#snippet footer()}
    <button class="btn" onclick={() => (removeOpen = false)}>Abbrechen</button>
    <button class="btn btn-danger" onclick={remove} disabled={busy}>Löschen</button>
  {/snippet}
</Modal>

<style>
  .sk {
    height: 320px;
  }
  .none {
    display: grid;
    justify-items: center;
    gap: 12px;
    padding: 48px 24px;
    text-align: center;
  }
  .none p {
    max-width: 460px;
  }
  .stack :global(.ask) {
    margin-bottom: 0;
  }
  .notice {
    display: flex;
    align-items: center;
    gap: 10px;
    padding-block: 14px;
  }
  .two {
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 360px), 1fr));
  }
  .up-title {
    margin-top: 2px;
    font-size: 21px;
    font-weight: 650;
    letter-spacing: -0.02em;
    overflow-wrap: anywhere;
  }
  .lead {
    margin-bottom: 16px;
  }
  .week {
    display: grid;
    grid-template-columns: repeat(7, minmax(0, 1fr));
    gap: 8px;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .week li {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-height: 66px;
    padding: 10px 12px;
    border-radius: var(--r-md);
    background: var(--fill);
    border: 1px solid transparent;
  }
  .cell {
    font-size: 13.5px;
    font-weight: 600;
    overflow-wrap: anywhere;
  }
  .rest .cell {
    font-weight: 450;
    color: var(--text-3);
  }
  .week li.today,
  .order li.today {
    border-color: var(--c-activity);
  }
  .order {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .order li {
    display: flex;
    align-items: baseline;
    gap: 8px;
    padding: 9px 14px;
    border-radius: var(--r-md);
    background: var(--fill);
    border: 1px solid transparent;
    font-size: 14px;
    font-weight: 600;
    overflow-wrap: anywhere;
  }
  .buttons {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
    margin-top: 20px;
  }
  details {
    border-top: 1px solid var(--line);
  }
  summary {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 46px;
    padding: 8px 0;
    font-size: 14.5px;
    font-weight: 550;
    cursor: pointer;
    list-style: none;
  }
  summary::-webkit-details-marker {
    display: none;
  }
  summary .grow {
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .meta {
    display: block;
    font-weight: 450;
  }
  .plan-head {
    flex-wrap: wrap;
  }
  summary :global(svg) {
    flex: none;
    color: var(--text-3);
    transition: transform 0.15s;
  }
  details[open] summary :global(svg) {
    transform: rotate(90deg);
  }
  details ul {
    margin: 0 0 12px;
    padding: 0;
    list-style: none;
  }
  details li {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    padding: 4px 0;
    color: var(--text-2);
  }
  .foot {
    margin-top: 12px;
  }
  @media (max-width: 860px) {
    .week {
      grid-template-columns: 1fr;
      gap: 6px;
    }
    .week li {
      flex-direction: row;
      align-items: center;
      gap: 14px;
      min-height: 44px;
    }
    .week li .tiny {
      width: 20px;
    }
  }
</style>
