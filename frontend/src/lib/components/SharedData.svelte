<script lang="ts">
  import { ApiError, get } from "../api";
  import { NOT_SHARED } from "../consent";
  import Icon from "./Icon.svelte";
  import Modal from "./Modal.svelte";
  import Spinner from "./Spinner.svelte";

  /** Button that shows the exact data block for the AI – also before consenting. */
  let open = $state(false);
  let text = $state<string | null>(null);

  async function show() {
    open = true;
    text = null;
    try {
      text = (await get<{ context: string }>("/api/coach/context")).context;
    } catch (e) {
      text = e instanceof ApiError ? e.message : "Kontext konnte nicht geladen werden.";
    }
  }
</script>

<button class="btn btn-ghost btn-sm" type="button" onclick={show}><Icon name="eye" size={15} /> Geteilte Daten</button>

<Modal bind:open title="An die KI übermittelte Daten" wide>
  <p class="muted small">Genau dieser Datenblock wird mit deiner Frage an das Modell gesendet, dazu die letzten 20 Nachrichten des Chats und eine feste Anweisung mit dem gewählten Coach-Stil. {NOT_SHARED}</p>
  {#if text === null}
    <div class="center"><Spinner size={22} /></div>
  {:else}
    <pre class="context">{text}</pre>
  {/if}
</Modal>

<style>
  .context {
    margin-top: 14px;
    padding: 16px;
    border-radius: var(--r-md);
    background: var(--fill);
    font-size: 12.5px;
    line-height: 1.55;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    max-height: 60vh;
    overflow: auto;
  }
  .center {
    display: grid;
    place-items: center;
    padding: 32px;
  }
</style>
