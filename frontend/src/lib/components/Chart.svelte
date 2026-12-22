<script lang="ts">
  import { n, shortDate } from "../format";

  let {
    values,
    labels,
    color = "var(--c-load)",
    kind = "line",
    height = 190,
    unit = "",
    digits = 0,
    band = null,
    zeroBased = false,
    labelFormat = shortDate,
    highlightLast = true,
    dots = null,
    dotsLabel = "gemessen",
    pale = null,
  }: {
    values: (number | null)[];
    labels: string[];
    color?: string;
    kind?: "line" | "bar";
    height?: number;
    unit?: string;
    digits?: number;
    band?: [number, number] | null;
    zeroBased?: boolean;
    labelFormat?: (label: string) => string;
    highlightLast?: boolean;
    /** Second value per slot, same length as ``values``: dots behind a smoothed line, ticks across bars. */
    dots?: (number | null)[] | null;
    dotsLabel?: string;
    /** Bars drawn pale, e.g. incomplete days. */
    pale?: boolean[] | null;
  } = $props();

  const uid = $props.id();
  let width = $state(600);
  let hover = $state<number | null>(null);
  let root: HTMLDivElement | undefined = $state();

  const P = { l: 6, r: 44, t: 12, b: 26 };
  const innerW = $derived(Math.max(10, width - P.l - P.r));
  const innerH = $derived(height - P.t - P.b);

  const nums = $derived(values.filter((v): v is number => typeof v === "number"));
  const hasData = $derived(nums.length > 0);
  /** Sparse series (e.g. weigh-ins) are joined across gaps and drawn with point markers. */
  const sparse = $derived(kind === "line" && nums.length < values.length * 0.5);

  const ticks = $derived.by(() => {
    const pool = [...nums];
    if (dots) pool.push(...dots.filter((v): v is number => typeof v === "number"));
    if (band) pool.push(band[0], band[1]);
    if (!pool.length) return [0, 1];
    let lo = zeroBased || kind === "bar" ? 0 : Math.min(...pool);
    let hi = Math.max(...pool);
    if (lo === hi) {
      // Flat series: zero-based charts keep 0 at the bottom (all zeros → 0…1).
      if (lo === 0 || zeroBased || kind === "bar") hi = Math.max(hi, 0) + (hi > 0 ? hi * 0.25 : 1);
      else {
        lo -= 1;
        hi += 1;
      }
    }
    const span = hi - lo;
    const rawStep = span / 3;
    const mag = 10 ** Math.floor(Math.log10(rawStep));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= rawStep) ?? rawStep;
    const start = Math.floor(lo / step) * step;
    const out: number[] = [];
    for (let v = start; v <= hi + step * 0.999; v += step) out.push(Number(v.toFixed(6)));
    return out.length >= 2 ? out : [lo, hi];
  });
  /** Decimals of the axis: as many as needed to tell the ticks apart. */
  const axisDigits = $derived([0, 1, 2, 3, 4, 5].find((d) => ticks.every((t) => Math.abs(Number(t.toFixed(d)) - t) < 1e-9)) ?? 6);
  const axisLabel = (t: number) => (Math.abs(t) >= 1e6 ? `${n(t / 1e6, 1)} Mio` : n(t, t % 1 === 0 && axisDigits < 2 ? 0 : axisDigits));
  const yLo = $derived(ticks[0]);
  const yHi = $derived(ticks[ticks.length - 1]);

  const slot = $derived(values.length ? innerW / values.length : innerW);
  const x = (i: number) => (kind === "bar" ? P.l + slot * i + slot / 2 : values.length <= 1 ? P.l + innerW / 2 : P.l + (i * innerW) / (values.length - 1));
  const y = (v: number) => P.t + (1 - (v - yLo) / (yHi - yLo || 1)) * innerH;

  const line = $derived.by(() => {
    let d = "";
    let pen = false;
    values.forEach((v, i) => {
      if (typeof v !== "number") {
        if (!sparse) pen = false;
        return;
      }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`;
      pen = true;
    });
    return d;
  });

  const area = $derived.by(() => {
    // Area only under contiguous segments; none for sparse series.
    let d = "";
    if (sparse) return d;
    let seg: number[] = [];
    const close = () => {
      if (seg.length > 1) {
        d += `M${x(seg[0]).toFixed(1)} ${(P.t + innerH).toFixed(1)}`;
        for (const i of seg) d += `L${x(i).toFixed(1)} ${y(values[i] as number).toFixed(1)}`;
        d += `L${x(seg[seg.length - 1]).toFixed(1)} ${(P.t + innerH).toFixed(1)}Z`;
      }
      seg = [];
    };
    values.forEach((v, i) => (typeof v === "number" ? seg.push(i) : close()));
    close();
    return d;
  });

  const xLabelIdx = $derived.by(() => {
    const count = labels.length;
    if (count <= 1) return [0];
    const target = Math.max(2, Math.min(6, Math.floor(innerW / 72)));
    const step = Math.max(1, Math.round((count - 1) / (target - 1)));
    const idx: number[] = [];
    for (let i = 0; i < count; i += step) idx.push(i);
    if (idx[idx.length - 1] !== count - 1) {
      if (count - 1 - idx[idx.length - 1] < step / 2 || ((count - 1 - idx[idx.length - 1]) * innerW) / (count - 1) < 84) idx.pop();
      idx.push(count - 1);
    }
    return idx;
  });

  const barW = $derived(Math.max(2, Math.min(28, slot * 0.62)));
  const lastIdx = $derived(values.findLastIndex((v) => typeof v === "number"));

  function onMove(e: PointerEvent) {
    const rect = (e.currentTarget as SVGElement).getBoundingClientRect();
    const px = e.clientX - rect.left;
    let i: number;
    if (kind === "bar") i = Math.floor((px - P.l) / slot);
    else i = Math.round(((px - P.l) / innerW) * (values.length - 1));
    i = Math.max(0, Math.min(values.length - 1, i));
    if (sparse) {
      // Between two measurements there is nothing to show: jump to the nearest one.
      const at = i;
      values.forEach((v, k) => {
        if (typeof v === "number" && (typeof values[i] !== "number" || Math.abs(k - at) < Math.abs(i - at))) i = k;
      });
    }
    hover = i;
  }

  const tipX = $derived(hover === null ? 0 : x(hover));
  const tipLeft = $derived(Math.max(60, Math.min(width - 60, tipX)));
</script>

<svelte:window onpointerdown={(e) => hover !== null && !root?.contains(e.target as Node) && (hover = null)} />

<div class="chart" bind:this={root} bind:clientWidth={width}>
  {#if hasData}
    <svg
      {width}
      {height}
      role="img"
      aria-label="Diagramm"
      onpointermove={onMove}
      onpointerdown={onMove}
      onpointerleave={(e) => e.pointerType === "mouse" && (hover = null)}
    >
      <defs>
        <linearGradient id={`g-${uid}`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stop-opacity="0.28" style:stop-color={color} />
          <stop offset="100%" stop-opacity="0" style:stop-color={color} />
        </linearGradient>
      </defs>

      {#each ticks as t (t)}
        <line x1={P.l} x2={P.l + innerW} y1={y(t)} y2={y(t)} class="grid" />
        <text x={width - 4} y={y(t) + 4} text-anchor="end" class="axis num">{axisLabel(t)}</text>
      {/each}

      {#if band}
        <rect x={P.l} width={innerW} y={y(band[1])} height={Math.max(0, y(band[0]) - y(band[1]))} class="band" />
      {/if}

      {#if kind === "bar"}
        {#each values as v, i (i)}
          {#if typeof v === "number" && v > yLo}
            <rect
              x={x(i) - barW / 2}
              y={y(Math.max(v, yLo))}
              width={barW}
              height={Math.max(1, P.t + innerH - y(Math.max(v, yLo)))}
              rx={Math.min(5, barW / 2)}
              style:fill={color}
              style:opacity={hover === null ? (pale ? (pale[i] ? 0.3 : 1) : highlightLast && i !== lastIdx ? 0.55 : 1) : hover === i ? 1 : 0.35}
            />
          {/if}
        {/each}
        {#if dots}
          {#each dots as v, i (i)}
            {#if typeof v === "number"}<line x1={x(i) - slot * 0.42} x2={x(i) + slot * 0.42} y1={y(v)} y2={y(v)} class="tick" />{/if}
          {/each}
        {/if}
      {:else}
        <path d={area} style:fill={`url(#g-${uid})`} />
        <path d={line} fill="none" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" style:stroke={color} />
        {#if dots}
          {#each dots as v, i (i)}
            {#if typeof v === "number"}<circle cx={x(i)} cy={y(v)} r="2" class="raw" />{/if}
          {/each}
        {:else if sparse}
          {#each values as v, i (i)}
            {#if typeof v === "number" && i !== lastIdx}<circle cx={x(i)} cy={y(v)} r="2.5" style:fill={color} />{/if}
          {/each}
        {/if}
        {#if lastIdx >= 0 && hover === null}
          <circle cx={x(lastIdx)} cy={y(values[lastIdx] as number)} r="4" class="dot" style:fill={color} />
        {/if}
      {/if}

      {#each xLabelIdx as i (i)}
        <text x={x(i)} y={height - 6} text-anchor={i === 0 && (kind === "line" || x(i) < 40) ? "start" : i === labels.length - 1 && kind === "line" ? "end" : "middle"} class="axis">
          {labelFormat(labels[i])}
        </text>
      {/each}

      {#if hover !== null}
        <line x1={tipX} x2={tipX} y1={P.t} y2={P.t + innerH} class="cursor" />
        {#if kind === "line" && typeof values[hover] === "number"}
          <circle cx={tipX} cy={y(values[hover] as number)} r="4.5" class="dot" style:fill={color} />
        {/if}
      {/if}
    </svg>
    {#if hover !== null}
      <div class="tip" style:left={`${tipLeft}px`}>
        <span class="tip-val num">{typeof values[hover] === "number" ? `${n(values[hover], digits)}${unit ? ` ${unit}` : ""}` : "keine Daten"}</span>
        {#if dots && typeof dots[hover] === "number"}<span class="tip-label num">{dotsLabel} {n(dots[hover], digits)}{unit ? ` ${unit}` : ""}</span>{/if}
        <span class="tip-label">{labelFormat(labels[hover])}</span>
      </div>
    {/if}
  {:else}
    <div class="empty" style:height={`${height}px`}>Noch keine Daten</div>
  {/if}
</div>

<style>
  .chart {
    position: relative;
    width: 100%;
    user-select: none;
  }
  svg {
    display: block;
    overflow: visible;
    touch-action: pan-y;
  }
  .grid {
    stroke: var(--grid);
    stroke-width: 1;
  }
  .axis {
    fill: var(--text-3);
    font-size: 11px;
  }
  .band {
    fill: var(--fill);
  }
  .cursor {
    stroke: var(--line-strong);
    stroke-width: 1;
  }
  .raw {
    fill: var(--text-3);
    opacity: 0.6;
  }
  .tick {
    stroke: var(--text);
    stroke-width: 2;
    stroke-linecap: round;
  }
  .dot {
    stroke: var(--card);
    stroke-width: 2;
  }
  .tip {
    position: absolute;
    top: -6px;
    transform: translate(-50%, -100%);
    background: var(--card-strong);
    border: 1px solid var(--line-strong);
    border-radius: 10px;
    padding: 6px 10px;
    display: flex;
    flex-direction: column;
    align-items: center;
    pointer-events: none;
    white-space: nowrap;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    z-index: 2;
  }
  .tip-val {
    font-size: 14px;
    font-weight: 650;
  }
  .tip-label {
    font-size: 11px;
    color: var(--text-3);
  }
  .empty {
    display: grid;
    place-items: center;
    color: var(--text-3);
    font-size: 13px;
    border: 1px dashed var(--line);
    border-radius: var(--r-md);
  }
</style>
