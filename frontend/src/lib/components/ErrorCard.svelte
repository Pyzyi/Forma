<script lang="ts">
  import { app } from "../app.svelte";

  /** By default every page reloads its data; pages with other data pass their own way. */
  let { message, onretry = () => void app.dataVersion++ }: { message: string; onretry?: () => void } = $props();
</script>

<div class="card" role="alert">
  <p class="error-text">{message}</p>
  <button class="btn btn-sm" type="button" onclick={onretry}>Erneut versuchen</button>
</div>

<style>
  .card {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 12px;
    margin-bottom: var(--s-4);
  }
</style>
