<script lang="ts">
  import { app } from "../app.svelte";
  import { addDays, dayTitle } from "../format";
  import { router } from "../router.svelte";
  import Icon from "./Icon.svelte";

  /** Previous/next day; keeps the other query parameters. */
  let { day }: { day: string } = $props();
  const today = $derived(app.today);
  let before: HTMLButtonElement | undefined = $state();

  function go(to: string) {
    const q = new URLSearchParams(router.query);
    if (to >= today) q.delete("day");
    else q.set("day", to);
    router.go(`${router.path}${q.size ? `?${q}` : ""}`, true);
    if (to >= today) before?.focus(); // "next" is about to be disabled
  }
</script>

<div class="daynav">
  <button bind:this={before} class="nav" type="button" aria-label="Vorheriger Tag" onclick={() => go(addDays(day, -1))}><Icon name="chevronLeft" size={17} /></button>
  <span class="when" aria-live="polite">{dayTitle(day, today)}</span>
  <button class="nav" type="button" aria-label="Nächster Tag" disabled={day >= today} onclick={() => go(addDays(day, 1))}><Icon name="chevronRight" size={17} /></button>
</div>

<style>
  .daynav {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .when {
    font-weight: 600;
    font-size: 14px;
  }
  .nav {
    width: 40px;
    height: 40px;
    display: grid;
    place-items: center;
    border-radius: 12px;
    border: 1px solid var(--line);
    background: var(--fill);
    cursor: pointer;
  }
  .nav:disabled {
    opacity: 0.35;
    cursor: default;
  }
</style>
