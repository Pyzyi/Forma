<script lang="ts">
  import { SOURCE_LABEL } from "../labels";

  let { source }: { source: string | null | undefined } = $props();
  const color = $derived(source === "garmin" ? "var(--c-hrv)" : source === "hevy" ? "var(--c-activity)" : "var(--text-3)");
</script>

{#if source}
  <span class="badge" title={`Quelle: ${SOURCE_LABEL[source] ?? source}`}>
    <span class="dot" style:background={color}></span>{SOURCE_LABEL[source] ?? source}
  </span>
{/if}

<style>
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 20px;
    padding: 0 8px;
    border-radius: 999px;
    background: var(--fill);
    color: var(--text-2);
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.01em;
    white-space: nowrap;
  }
  .dot {
    width: 6px;
    height: 6px;
  }
</style>
