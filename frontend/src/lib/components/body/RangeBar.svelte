<script lang="ts">
  import type { LabPoint } from "../../types";

  /** Where a result lies relative to the laboratory's own range (shaded). */
  let { point }: { point: LabPoint } = $props();

  const clamp = (v: number) => Math.max(3, Math.min(97, v));
  const bar = $derived.by(() => {
    const { value: v, ref_low: lo, ref_high: hi } = point;
    if (lo !== null && hi !== null && hi > lo) return { from: 25, to: 75, at: clamp(25 + ((v - lo) / (hi - lo)) * 50) };
    if (hi !== null && hi > 0) return { from: 0, to: 70, at: clamp((v / hi) * 70) };
    if (lo !== null && lo > 0) return { from: 30, to: 100, at: clamp((v / lo) * 30) };
    return null;
  });
</script>

<span class="bar" aria-hidden="true">
  {#if bar}
    <span class="ref" style:left={`${bar.from}%`} style:width={`${bar.to - bar.from}%`}></span>
    <span class={["at", { out: point.status === "low" || point.status === "high" }]} style:left={`${bar.at}%`}></span>
  {/if}
</span>

<style>
  .bar {
    position: relative;
    display: block;
    height: 6px;
    border-radius: 3px;
    background: var(--fill);
  }
  .ref {
    position: absolute;
    inset-block: 0;
    border-radius: 3px;
    background: color-mix(in srgb, var(--text-3) 55%, transparent);
  }
  .at {
    position: absolute;
    top: -4px;
    width: 14px;
    height: 14px;
    margin-left: -7px;
    border-radius: 50%;
    border: 3px solid var(--card);
    background: var(--text);
  }
  .at.out {
    background: var(--c-activity);
  }
</style>
