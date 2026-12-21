<script lang="ts">
  import { parse, type Inline } from "../markdown";

  let { source }: { source: string } = $props();
  const blocks = $derived(parse(source));
</script>

{#snippet inl(parts: Inline[])}
  {#each parts as p, i (i)}
    {#if p.t === "strong"}<strong>{p.v}</strong>{:else if p.t === "em"}<em>{p.v}</em>{:else if p.t === "code"}<code>{p.v}</code>{:else}{p.v}{/if}
  {/each}
{/snippet}

<div class="md">
  {#each blocks as b, i (i)}
    {#if b.t === "h"}
      <h4>{@render inl(b.c)}</h4>
    {:else if b.t === "ul"}
      <ul>{#each b.items as item, j (j)}<li>{@render inl(item)}</li>{/each}</ul>
    {:else if b.t === "ol"}
      <ol>{#each b.items as item, j (j)}<li>{@render inl(item)}</li>{/each}</ol>
    {:else}
      <p>{@render inl(b.c)}</p>
    {/if}
  {/each}
</div>

<style>
  .md {
    display: flex;
    flex-direction: column;
    gap: 10px;
    line-height: 1.6;
  }
  h4 {
    margin: 6px 0 0;
    font-size: 14px;
    font-weight: 650;
  }
  ul,
  ol {
    margin: 0;
    padding-left: 20px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  code {
    font-size: 0.9em;
    padding: 1px 5px;
    border-radius: 5px;
    background: var(--fill-2);
  }
  em {
    color: var(--text-2);
  }
</style>
