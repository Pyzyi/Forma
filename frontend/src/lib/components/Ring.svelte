<script lang="ts">
  import type { Snippet } from "svelte";

  let {
    value,
    max = 100,
    size = 168,
    stroke = 14,
    color = "var(--c-good)",
    track = "var(--fill-2)",
    children,
  }: { value: number | null; max?: number; size?: number; stroke?: number; color?: string; track?: string; children?: Snippet } =
    $props();

  const r = $derived((size - stroke) / 2);
  const circ = $derived(2 * Math.PI * r);
  let mounted = $state(false);
  $effect(() => {
    const id = requestAnimationFrame(() => (mounted = true));
    return () => cancelAnimationFrame(id);
  });
  const fraction = $derived(value === null ? 0 : Math.max(0, Math.min(1, value / max)));
  const offset = $derived(circ * (1 - (mounted ? fraction : 0)));
</script>

<div class="ring" style:width={`${size}px`} style:height={`${size}px`}>
  <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
    <circle cx={size / 2} cy={size / 2} {r} fill="none" stroke-width={stroke} style:stroke={track} />
    <circle
      class="arc"
      cx={size / 2}
      cy={size / 2}
      {r}
      fill="none"
      stroke-width={stroke}
      stroke-linecap="round"
      stroke-dasharray={circ}
      stroke-dashoffset={offset}
      transform={`rotate(-90 ${size / 2} ${size / 2})`}
      style:stroke={color}
    />
  </svg>
  <div class="center">{@render children?.()}</div>
</div>

<style>
  .ring {
    position: relative;
    flex: none;
  }
  .arc {
    transition: stroke-dashoffset 1.1s var(--ease);
  }
  .center {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    text-align: center;
  }
</style>
