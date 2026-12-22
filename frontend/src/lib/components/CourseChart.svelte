<script lang="ts">
  import { clockTime, n } from "../format";
  import type { Band, Point } from "../types";

  /** Course over a day. x = minutes since midnight (negative: evening before). */
  let {
    points,
    bands = [],
    color,
    from = 0,
    to = 1440,
    lo = null,
    hi = null,
    ticks = 3,
    height = 150,
    unit = "",
    label,
    range = null,
    maxGap = 30,
    preview = false,
  }: {
    points: Point[];
    bands?: Band[];
    color: string;
    from?: number;
    to?: number;
    lo?: number | null;
    hi?: number | null;
    ticks?: number;
    height?: number;
    unit?: string;
    label: string;
    /** Shaded value range, e.g. a baseline. */
    range?: [number, number] | null;
    /** Longer pauses (watch off) break the line. */
    maxGap?: number;
    /** Small version for tiles: no value axis, no cursor. */
    preview?: boolean;
  } = $props();

  let width = $state(320);
  let hover = $state<number | null>(null);
  let root: HTMLDivElement | undefined = $state();

  const right = $derived(preview ? 4 : 34);
  const innerW = $derived(Math.max(10, width - right - 2));
  const innerH = $derived(height - 8 - 20);
  const steps = [1, 2, 5, 10, 20, 25, 40, 50, 100, 200];
  const scale = $derived.by(() => {
    const v = points.map((p) => p[1]);
    if (range) v.push(...range);
    const min = lo ?? Math.min(...v);
    const max = hi ?? Math.max(...v);
    const step = steps.find((s) => s >= (max - min) / ticks) ?? 200;
    const a = lo ?? Math.floor(min / step) * step;
    const b = hi ?? Math.max(a + step, Math.ceil(max / step) * step);
    const t: number[] = [];
    for (let x = a; x <= b; x += step) t.push(x);
    return { a, b, t };
  });
  const x = (m: number) => 2 + ((m - from) / (to - from)) * innerW;
  const y = (v: number) => 8 + (1 - (v - scale.a) / (scale.b - scale.a)) * innerH;

  const paths = $derived.by(() => {
    let line = "";
    let area = "";
    let start = 0;
    const base = (8 + innerH).toFixed(1);
    points.forEach(([m, v], i) => {
      const breaks = i === 0 || m - points[i - 1][0] > maxGap;
      const at = `${x(m).toFixed(1)} ${y(v).toFixed(1)}`;
      if (breaks) {
        if (i) area += `L${x(points[i - 1][0]).toFixed(1)} ${base}L${x(start).toFixed(1)} ${base}Z`;
        start = m;
      }
      line += `${breaks ? "M" : "L"}${at}`;
      area += `${breaks ? "M" : "L"}${at}`;
    });
    if (points.length) area += `L${x(points[points.length - 1][0]).toFixed(1)} ${base}L${x(start).toFixed(1)} ${base}Z`;
    return { line, area };
  });

  const hours = $derived.by(() => {
    const span = to - from;
    const step = span > 900 ? 360 : span > 360 ? 120 : 60;
    const out: number[] = [];
    for (let m = Math.ceil(from / step) * step; m <= to; m += step) out.push(m);
    return out;
  });
  const shown = $derived(bands.filter((b) => b.end > from && b.start < to));
  const bandColor = (b: Band) => (b.kind === "sleep" ? "var(--c-sleep)" : "var(--c-activity)");

  function onMove(e: PointerEvent) {
    if (!points.length) return;
    const px = e.clientX - (e.currentTarget as SVGElement).getBoundingClientRect().left;
    const m = from + ((px - 2) / innerW) * (to - from);
    let a = 0;
    let b = points.length - 1;
    while (a < b) {
      const mid = (a + b) >> 1;
      if (points[mid][0] < m) a = mid + 1;
      else b = mid;
    }
    hover = a > 0 && m - points[a - 1][0] < points[a][0] - m ? a - 1 : a;
  }
  const active = $derived(hover !== null && hover < points.length ? points[hover] : null);
  const activeBand = $derived(active ? shown.find((b) => active[0] >= b.start && active[0] <= b.end) : undefined);
  const latest = $derived(points.at(-1));
</script>

<svelte:window onpointerdown={(e) => hover !== null && !root?.contains(e.target as Node) && (hover = null)} />

<div class="course" bind:this={root} bind:clientWidth={width} style:height={`${height}px`}>
  {#if points.length}
    <!-- The cursor is a convenience; the same figures are listed next to the chart. -->
    <svg {width} {height} role="img" aria-label={label} onpointermove={preview ? undefined : onMove} onpointerdown={preview ? undefined : onMove} onpointerleave={(e) => e.pointerType === "mouse" && (hover = null)}>
      {#each shown as b, i (i)}
        <rect x={x(Math.max(from, b.start))} width={Math.max(1, x(Math.min(to, b.end)) - x(Math.max(from, b.start)))} y="8" height={innerH} style:fill={bandColor(b)} opacity="0.12" />
      {/each}
      {#if range}<rect x="2" width={innerW} y={y(range[1])} height={Math.max(0, y(range[0]) - y(range[1]))} style:fill="var(--fill-2)" />{/if}
      {#if !preview}
        {#each scale.t as t (t)}
          <line x1="2" x2={2 + innerW} y1={y(t)} y2={y(t)} class="gridline" />
          <text x={width} y={y(t) + 4} text-anchor="end" class="axis num">{n(t)}</text>
        {/each}
      {/if}
      <path d={paths.area} style:fill={color} opacity="0.13" />
      <path d={paths.line} fill="none" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round" style:stroke={color} />
      {#if latest && !active}<circle cx={x(latest[0])} cy={y(latest[1])} r="4" class="dot" style:fill={color} />{/if}
      {#each hours as m, i (m)}
        <text x={x(m)} y={height - 3} text-anchor={i === 0 && x(m) < 14 ? "start" : i === hours.length - 1 && x(m) > innerW - 14 ? "end" : "middle"} class="axis num">{clockTime(m)}</text>
      {/each}
      {#if active}
        <line x1={x(active[0])} x2={x(active[0])} y1="8" y2={8 + innerH} class="cursor" />
        <circle cx={x(active[0])} cy={y(active[1])} r="4.5" class="dot" style:fill={color} />
      {/if}
    </svg>
    {#if active}
      <div class={["tip", { left: x(active[0]) > width / 2 }]} style:left={`${x(active[0])}px`}>
        <strong class="num">{n(active[1])}{unit ? ` ${unit}` : ""}</strong>
        <span>{clockTime(active[0])}{activeBand ? ` · ${activeBand.title}` : ""}</span>
      </div>
    {/if}
  {:else}
    <div class="empty">Noch kein Verlauf für diesen Tag</div>
  {/if}
</div>

<style>
  .course {
    position: relative;
    width: 100%;
    user-select: none;
    -webkit-user-select: none;
  }
  svg {
    display: block;
    overflow: visible;
    touch-action: pan-y;
  }
  .gridline {
    stroke: var(--grid);
  }
  .axis {
    fill: var(--text-3);
    font-size: 11px;
  }
  .cursor {
    stroke: var(--text-2);
    opacity: 0.6;
  }
  .dot {
    stroke: var(--card);
    stroke-width: 2;
  }
  .tip {
    position: absolute;
    top: 10px;
    transform: translateX(12px);
    display: flex;
    flex-direction: column;
    max-width: 180px;
    padding: 6px 10px;
    border-radius: 10px;
    background: var(--card-strong);
    border: 1px solid var(--line-strong);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    font-size: 11px;
    color: var(--text-2);
    white-space: nowrap;
    pointer-events: none;
    z-index: 2;
  }
  .tip.left {
    transform: translateX(calc(-100% - 12px));
  }
  .tip span {
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 100%;
  }
  .tip strong {
    font-size: 14px;
    color: var(--text);
  }
  .empty {
    height: 100%;
    display: grid;
    place-items: center;
    color: var(--text-3);
    font-size: 13px;
    border: 1px dashed var(--line);
    border-radius: var(--r-md);
  }
</style>
