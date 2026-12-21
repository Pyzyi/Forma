<script lang="ts">
  let { size = 28, wordmark = true }: { size?: number; wordmark?: boolean } = $props();
  const id = $props.id();
</script>

<span class="logo">
  <svg width={size} height={size} viewBox="0 0 512 512" aria-hidden="true">
    <defs>
      <linearGradient id="{id}-g" x1="140" y1="400" x2="400" y2="110" gradientUnits="userSpaceOnUse">
        <stop offset="0" stop-color="#0a84ff" />
        <stop offset=".5" stop-color="#32d4c4" />
        <stop offset="1" stop-color="#30d158" />
      </linearGradient>
    </defs>
    <rect x="4" y="4" width="504" height="504" rx="114" class="tile" />
    <g transform="translate(-10 -12)" fill="none" stroke-linecap="round" stroke-linejoin="round">
      <path d="M168 392V240a96 96 0 0 1 96-96h100" stroke="url(#{id}-g)" stroke-width="58" />
      <path d="M168 284h44l26-46 38 84 24-38h52" stroke="#f5f5f7" stroke-width="30" />
    </g>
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
    fill: #17171b;
    stroke: rgb(255 255 255 / 0.1);
    stroke-width: 8;
  }
  .word {
    font-size: 18px;
    font-weight: 700;
    letter-spacing: -0.03em;
  }
</style>
