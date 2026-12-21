<script lang="ts">
  let {
    values,
    color = "var(--text-2)",
    height = 36,
    band = null,
  }: { values: (number | null)[]; color?: string; height?: number; band?: [number, number] | null } = $props();

  let width = $state(120);
  const pad = 3;

  const domain = $derived.by(() => {
    const nums = values.filter((v): v is number => typeof v === "number");
    if (band) nums.push(band[0], band[1]);
    if (!nums.length) return [0, 1] as const;
    const lo = Math.min(...nums);
    const hi = Math.max(...nums);
    return lo === hi ? ([lo - 1, hi + 1] as const) : ([lo, hi] as const);
  });

  const x = (i: number) => (values.length <= 1 ? width / 2 : pad + (i * (width - 2 * pad)) / (values.length - 1));
  const y = (v: number) => pad + (1 - (v - domain[0]) / (domain[1] - domain[0])) * (height - 2 * pad);

  const path = $derived.by(() => {
    let d = "";
    let pen = false;
    values.forEach((v, i) => {
      if (typeof v !== "number") {
        pen = false;
        return;
      }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`;
      pen = true;
    });
    return d;
  });
  const lastIdx = $derived(values.findLastIndex((v) => typeof v === "number"));
</script>

<div class="spark" bind:clientWidth={width} style:height={`${height}px`}>
  <svg {width} {height} aria-hidden="true">
    {#if band}
      <rect x="0" y={y(band[1])} {width} height={Math.max(0, y(band[0]) - y(band[1]))} class="band" />
    {/if}
    <path d={path} fill="none" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round" style:stroke={color} />
    {#if lastIdx >= 0}
      <circle cx={x(lastIdx)} cy={y(values[lastIdx] as number)} r="3" style:fill={color} />
    {/if}
  </svg>
</div>

<style>
  .spark {
    width: 100%;
  }
  svg {
    display: block;
    overflow: visible;
  }
  .band {
    fill: var(--fill);
  }
</style>
