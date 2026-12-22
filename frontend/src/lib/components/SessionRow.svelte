<script lang="ts">
  import { duration, km, n, tsDate, tsTime } from "../format";
  import type { Session } from "../types";
  import Icon from "./Icon.svelte";
  import SourceBadge from "./SourceBadge.svelte";

  let { s, onclick }: { s: Session; onclick?: () => void } = $props();

  const icon = $derived(
    s.kind === "strength"
      ? "training"
      : s.activity_type?.includes("run")
        ? "run"
        : s.activity_type?.includes("cycl") || s.activity_type?.includes("bik")
          ? "bike"
          : s.activity_type?.includes("swim")
            ? "swim"
            : s.activity_type?.includes("walk") || s.activity_type?.includes("hik")
              ? "walk"
              : "bolt",
  );
  const tint = $derived(s.kind === "strength" ? "var(--c-activity)" : "var(--c-load)");
</script>

<button class="row-btn" type="button" {onclick}>
  <span class="ico" style:color={tint} style:background={`color-mix(in srgb, ${tint} 14%, transparent)`}><Icon name={icon} size={19} /></span>
  <span class="main">
    <span class="title-line">
      <span class="name">{s.title}</span>
      {#each s.sources as src (src)}<SourceBadge source={src} />{/each}
    </span>
    <span class="meta">{tsDate(s.start_ts)} · {tsTime(s.start_ts)} · {duration(s.duration_s)}</span>
  </span>
  <span class="stats">
    {#if s.kind === "strength" && s.tonnage_kg !== undefined}
      <span class="stat"><span class="v num">{n(s.tonnage_kg / 1000, 1)} t</span><span class="k">Volumen</span></span>
      <span class="stat hide-sm"><span class="v num">{s.work_sets}</span><span class="k">Sätze</span></span>
    {:else if s.distance_m}
      <span class="stat"><span class="v num">{km(s.distance_m)}</span><span class="k">Distanz</span></span>
    {/if}
    <span class="stat hide-sm"><span class="v num">{s.avg_hr ? `${s.avg_hr}` : "–"}</span><span class="k">Ø HF</span></span>
    <span class="stat hide-sm"><span class="v num">{s.training_load ? n(s.training_load) : "–"}</span><span class="k">Belastung</span></span>
  </span>
  <span class="chev"><Icon name="chevronRight" size={16} /></span>
</button>

<style>
  .row-btn {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 12px 10px;
    border: 0;
    border-radius: 14px;
    background: transparent;
    text-align: left;
    cursor: pointer;
    transition: background 0.15s;
  }
  .row-btn:hover {
    background: var(--fill);
  }
  .ico {
    width: 40px;
    height: 40px;
    border-radius: 12px;
    display: grid;
    place-items: center;
    flex: none;
  }
  .main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .title-line {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .name {
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .meta {
    font-size: 12.5px;
    color: var(--text-3);
  }
  .stats {
    display: flex;
    gap: 22px;
  }
  .stat {
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    min-width: 46px;
  }
  .v {
    font-weight: 600;
    font-size: 14px;
  }
  .k {
    font-size: 11px;
    color: var(--text-3);
  }
  .chev {
    color: var(--text-3);
  }
  @media (max-width: 700px) {
    .hide-sm {
      display: none;
    }
    .title-line :global(.badge) {
      display: none;
    }
  }
</style>
