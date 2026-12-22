<script lang="ts">
  import { clockTime, duration } from "../format";
  import type { Band, DayEvent } from "../types";
  import Icon from "./Icon.svelte";

  /** What moved the Body Battery; without a report just sleep and workouts. */
  let { events, bands }: { events: DayEvent[]; bands: Band[] } = $props();

  const META = {
    sleep: { label: "Schlaf", icon: "sleep", color: "var(--c-sleep)" },
    nap: { label: "Nickerchen", icon: "sleep", color: "var(--c-sleep)" },
    activity: { label: "Aktivität", icon: "training", color: "var(--c-activity)" },
    stress: { label: "Stressphase", icon: "stress", color: "var(--c-stress)" },
    recovery: { label: "Erholung", icon: "check", color: "var(--c-good)" },
  } as const;

  const rows = $derived.by(() => {
    const fromBands: DayEvent[] = bands.map((b) => ({ type: b.kind === "sleep" ? "sleep" : "activity", start: b.start, minutes: b.end - b.start }));
    const list = events.length ? events : fromBands;
    return list.toSorted((a, b) => a.start - b.start).map((e) => {
      const end = e.start + e.minutes;
      const workout = e.type === "activity" ? bands.find((b) => b.kind !== "sleep" && b.start < end && b.end > e.start) : undefined;
      return { ...e, ...META[e.type], label: workout?.title ?? META[e.type].label };
    });
  });
</script>

{#if rows.length}
  <ul>
    {#each rows as r, i (i)}
      <li>
        <span style:color={r.color}><Icon name={r.icon} size={16} /></span>
        <span class="grow"><span class="name">{r.label}</span><span class="tiny faint num">{clockTime(r.start)} – {clockTime(r.start + r.minutes)} {r.type === "sleep" ? "" : ` · ${duration(r.minutes * 60)}`}</span></span>
        {#if r.impact !== undefined}<strong class="num">{r.impact > 0 ? "+" : r.impact < 0 ? "−" : "±"}{Math.abs(r.impact)}</strong>{/if}
      </li>
    {/each}
  </ul>
{:else}
  <p class="muted small">Für diesen Tag sind keine Ereignisse erfasst.</p>
{/if}

<style>
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  li {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 9px 0;
  }
  li + li {
    border-top: 1px solid var(--line);
  }
  .name {
    display: block;
    font-size: 14px;
    font-weight: 550;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
</style>
