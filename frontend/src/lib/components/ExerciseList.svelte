<script lang="ts">
  import { lastTime, planned } from "../plan";
  import type { PlannedExercise } from "../types";

  let { exercises }: { exercises: PlannedExercise[] } = $props();
</script>

{#if exercises.length}
  <ul>
    {#each exercises as ex, i (i)}
      {const last = $derived(lastTime(ex))}
      <li>
        <span class="what">
          <span class="name">{ex.title}</span>
          <span class="tiny faint num">{planned(ex)}</span>
        </span>
        <span class="last">
          {#if last}<span class="num strong">{last.load}</span><span class="tiny faint">zuletzt {last.date}</span>
          {:else}<span class="tiny faint">noch nie trainiert</span>{/if}
        </span>
      </li>
    {/each}
  </ul>
{:else}
  <p class="small muted">Diese Routine enthält keine Übungen.</p>
{/if}

<style>
  ul {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 330px), 1fr));
    column-gap: 32px;
    margin: 8px 0 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 14px;
    padding: 9px 0;
    border-top: 1px solid var(--line);
  }
  .what,
  .last {
    display: flex;
    flex-direction: column;
    gap: 1px;
    min-width: 0;
  }
  .name {
    font-size: 14px;
    font-weight: 550;
    overflow-wrap: anywhere;
  }
  .last {
    flex: none;
    align-items: flex-end;
    font-size: 14px;
  }
  .strong {
    font-weight: 650;
  }
</style>
