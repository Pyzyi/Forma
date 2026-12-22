<script lang="ts">
  import { duration } from "../format";

  /** Shares of a whole with a labelled legend, e.g. sleep stages. */
  let { parts, label }: { parts: { name: string; seconds: number; color: string }[]; label: string } = $props();
  const total = $derived(parts.reduce((a, p) => a + p.seconds, 0) || 1);
</script>

<div class="bar" role="img" aria-label={label}>
  {#each parts.filter((p) => p.seconds > 0) as p (p.name)}<span style:flex={p.seconds} style:background={p.color}></span>{/each}
</div>
<ul>
  {#each parts as p (p.name)}
    <li><i style:background={p.color}></i><span class="grow muted">{p.name}</span><strong class="num">{p.seconds ? duration(p.seconds) : "0 min"}</strong><span class="pct tiny faint num">{Math.round((p.seconds / total) * 100)} %</span></li>
  {/each}
</ul>

<style>
  .bar {
    display: flex;
    gap: 2px;
    height: 14px;
    border-radius: 7px;
    overflow: hidden;
  }
  ul {
    list-style: none;
    margin: 10px 0 0;
    padding: 0;
    font-size: 14px;
  }
  li {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 5px 0;
  }
  i {
    width: 9px;
    height: 9px;
    border-radius: 3px;
  }
  .pct {
    width: 40px;
    text-align: right;
  }
</style>
