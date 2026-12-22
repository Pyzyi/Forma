<script lang="ts">
  import { app } from "../app.svelte";
  import { relative } from "../format";
  import Icon from "./Icon.svelte";
  import Spinner from "./Spinner.svelte";
</script>

<button
  class="sync-chip"
  type="button"
  onclick={() => app.startSync()}
  disabled={app.sync?.running}
  aria-label={app.sync?.running ? "Synchronisation läuft" : `Jetzt synchronisieren, zuletzt ${relative(app.sync?.finished_at, app.clock)}`}
>
  {#if app.sync?.running}<Spinner size={14} /><span>Lädt …</span>{:else}<Icon name="refresh" size={15} /><span>{relative(app.sync?.finished_at, app.clock)}</span>{/if}
</button>

<style>
  .sync-chip {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    min-height: 40px;
    padding: 0 14px;
    border-radius: 999px;
    border: 1px solid var(--line-strong);
    background: var(--fill);
    font-size: 13px;
    font-weight: 600;
    white-space: nowrap;
    cursor: pointer;
  }
  .sync-chip:hover:not(:disabled) {
    background: var(--fill-2);
  }
  .sync-chip:disabled {
    color: var(--text-2);
  }
</style>
