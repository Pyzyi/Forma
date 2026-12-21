<script lang="ts">
  let { size = 28, wordmark = true }: { size?: number; wordmark?: boolean } = $props();
</script>

<span class="logo">
  <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true">
    <rect width="64" height="64" rx="16" class="tile" />
    <path d="M21 46V18h23" fill="none" class="stem" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round" />
    <path d="M21 32h15" fill="none" class="bar" stroke-width="6.5" stroke-linecap="round" />
  </svg>
  {#if wordmark}<span class="word">Forma</span>{/if}
</span>

<style>
  .logo {
    display: inline-flex;
    align-items: center;
    gap: 10px;
  }
  .tile {
    fill: var(--inverse);
  }
  .stem {
    stroke: var(--on-inverse);
  }
  .bar {
    stroke: var(--c-good);
  }
  .word {
    font-size: 18px;
    font-weight: 700;
    letter-spacing: -0.03em;
  }
</style>
