<script lang="ts">
  import { tick } from "svelte";
  import { MAX_SEQUENCE, WEEKDAYS } from "../plan";
  import type { Plan, Routine } from "../types";
  import Icon from "./Icon.svelte";
  import Segmented from "./Segmented.svelte";
  import Spinner from "./Spinner.svelte";

  let { start, routines, busy, onsave, oncancel }: { start: Plan | null; routines: Routine[]; busy: boolean; onsave: (plan: Plan) => void; oncancel: () => void } = $props();

  // Copied once: a background refresh must not undo what is being edited.
  // svelte-ignore state_referenced_locally
  const known = new Set(routines.map((r) => r.id));
  // svelte-ignore state_referenced_locally
  const initial = start;
  const valid = (id: string | null) => (id && known.has(id) ? id : null);
  let form = $state<HTMLFormElement | null>(null);
  let nextKey = 0;
  let kind = $state<Plan["kind"]>(initial?.kind ?? "week");
  let week = $state<(string | null)[]>(initial?.kind === "week" ? initial.week.map(valid) : Array(7).fill(null));
  let order = $state<{ key: number; id: string }[]>(initial?.kind === "sequence" ? initial.sequence.filter(valid).map((id) => ({ key: nextKey++, id })) : []);

  const groups = $derived.by(() => {
    const out = new Map<string, Routine[]>();
    for (const r of routines) out.set(r.folder ?? "", [...(out.get(r.folder ?? "") ?? []), r]);
    return [...out];
  });
  const titleOf = (id: string) => routines.find((r) => r.id === id)?.title ?? "Nicht mehr in Hevy";
  const empty = $derived(kind === "week" ? week.every((x) => !x) : !order.length);

  function move(i: number, by: number) {
    const next = [...order];
    [next[i], next[i + by]] = [next[i + by], next[i]];
    order = next;
    focusRow(i + by, by < 0 ? 0 : 1);
  }

  function remove(i: number) {
    order = order.filter((_, x) => x !== i);
    focusRow(Math.min(i, order.length - 1), 2);
  }

  /** Keep the focus at the row that was changed (button 0 up, 1 down, 2 remove). */
  async function focusRow(row: number, button: number) {
    await tick();
    const buttons = form?.querySelectorAll("li")[row]?.querySelectorAll("button");
    const target = buttons?.[button];
    (target?.disabled ? buttons?.[1 - button] : target)?.focus();
    if (!buttons) form?.querySelector<HTMLSelectElement>("#plan-add")?.focus();
  }

  let chosen = $state("");
  function add() {
    if (chosen) order = [...order, { key: nextKey++, id: chosen }];
    chosen = "";
  }

  function save(e: SubmitEvent) {
    e.preventDefault();
    onsave(kind === "week" ? { kind, week: $state.snapshot(week) } : { kind, sequence: order.map((o) => o.id) });
  }
</script>

{#snippet options()}
  {#each groups as [folder, list] (folder)}
    {#if folder}
      <optgroup label={folder}>{#each list as r (r.id)}<option value={r.id}>{r.title}</option>{/each}</optgroup>
    {:else}
      {#each list as r (r.id)}<option value={r.id}>{r.title}</option>{/each}
    {/if}
  {/each}
{/snippet}

<form class="card" onsubmit={save} bind:this={form}>
  <fieldset disabled={busy}>
  <div class="card-head head">
    <h2 class="title" tabindex="-1" {@attach (h) => h.focus({ preventScroll: true })}>Plan bearbeiten</h2>
    <Segmented
      label="Art des Plans"
      bind:value={kind}
      options={[
        { value: "week", label: "Feste Wochentage" },
        { value: "sequence", label: "Feste Reihenfolge" },
      ]}
    />
  </div>

  {#if kind === "week"}
    <p class="muted small">Jede Woche gleich. Ein ausgelassenes Training fällt aus, danach geht es mit dem nächsten Tag weiter.</p>
    <div class="rows">
      {#each WEEKDAYS as day, i (day)}
        <div class="day">
          <label for={`plan-${i}`}>{day}</label>
          <select id={`plan-${i}`} class={["select", { rest: !week[i] }]} bind:value={() => week[i] ?? "", (v) => (week[i] = v || null)}>
            <option value="">Ruhetag</option>
            {@render options()}
          </select>
        </div>
      {/each}
    </div>
  {:else}
    <p class="muted small">Unabhängig vom Wochentag. Lässt du einen Tag aus, verschiebt sich der Plan einfach; nach der letzten Routine beginnt er von vorn.</p>
    <ol class="rows">
      {#each order as o, i (o.key)}
        <li>
          <span class="nr num">{i + 1}</span>
          <span class="grow name">{titleOf(o.id)}</span>
          <button class="icon-btn" type="button" disabled={i === 0} aria-label={`${titleOf(o.id)} nach oben`} onclick={() => move(i, -1)}><Icon name="arrowUp" size={16} /></button>
          <button class="icon-btn" type="button" disabled={i === order.length - 1} aria-label={`${titleOf(o.id)} nach unten`} onclick={() => move(i, 1)}><Icon name="arrowDown" size={16} /></button>
          <button class="icon-btn" type="button" aria-label={`${titleOf(o.id)} entfernen`} onclick={() => remove(i)}><Icon name="x" size={16} /></button>
        </li>
      {/each}
    </ol>
    {#if order.length < MAX_SEQUENCE}
      <div class="add">
        <select id="plan-add" class="select" aria-label="Routine zum Hinzufügen" bind:value={chosen}>
          <option value="">Routine wählen …</option>
          {@render options()}
        </select>
        <button class="btn" type="button" onclick={add} disabled={!chosen}>Hinzufügen</button>
      </div>
    {:else}<p class="tiny faint">Mehr als {MAX_SEQUENCE} Einträge sind nicht möglich.</p>{/if}
  {/if}

  <div class="buttons">
    <button class="btn" type="button" onclick={oncancel} disabled={busy}>Abbrechen</button>
    <button class="btn btn-primary" disabled={busy || empty}>{#if busy}<Spinner />{/if} Plan speichern</button>
  </div>
  </fieldset>
</form>

<style>
  fieldset {
    min-width: 0;
    margin: 0;
    padding: 0;
    border: 0;
  }
  .title:focus {
    outline: none;
  }
  .add {
    display: flex;
    gap: 10px;
  }
  .add .select {
    flex: 1;
    min-width: 0;
  }
  .head {
    flex-wrap: wrap;
  }
  .rows {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin: 16px 0;
    padding: 0;
    list-style: none;
  }
  .day {
    display: grid;
    grid-template-columns: 96px minmax(0, 1fr);
    align-items: center;
    gap: 12px;
  }
  .day label {
    font-size: 14px;
    font-weight: 550;
  }
  .rest {
    color: var(--text-3);
  }
  li {
    display: flex;
    align-items: center;
    gap: 6px;
    min-height: 48px;
    padding: 4px 6px 4px 12px;
    border-radius: var(--r-md);
    background: var(--fill);
  }
  .nr {
    width: 22px;
    font-size: 13px;
    color: var(--text-3);
  }
  .name {
    min-width: 0;
    font-size: 14.5px;
    font-weight: 550;
    overflow-wrap: anywhere;
  }
  li .icon-btn:disabled {
    opacity: 0.3;
  }
  .buttons {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
    margin-top: 20px;
  }
</style>
