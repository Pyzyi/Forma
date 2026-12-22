<script lang="ts">
  import type { Snippet } from "svelte";
  import Modal from "./Modal.svelte";
  import Spinner from "./Spinner.svelte";

  /**
   * Re-authentication dialog for sensitive actions (export, erasure).
   * `confirmWord` additionally requires typing a word to prevent accidents.
   */
  let {
    open = $bindable(false),
    title,
    action,
    danger = false,
    confirmWord = null,
    onconfirm,
    children,
  }: {
    open?: boolean;
    title: string;
    action: string;
    danger?: boolean;
    confirmWord?: string | null;
    onconfirm: (password: string) => Promise<void>;
    children: Snippet;
  } = $props();

  let password = $state("");
  let word = $state("");
  let busy = $state(false);
  let error = $state<string | null>(null);

  $effect(() => {
    if (!open) {
      password = "";
      word = "";
      error = null;
    }
  });

  const ready = $derived(password.length > 0 && (!confirmWord || word.trim() === confirmWord));

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    if (!ready || busy) return;
    busy = true;
    error = null;
    try {
      await onconfirm(password);
      open = false;
    } catch (err) {
      error = err instanceof Error ? err.message : "Aktion fehlgeschlagen.";
    } finally {
      busy = false;
      password = "";
    }
  }
</script>

<Modal bind:open {title}>
  <form id="pw-prompt" class="stack" onsubmit={submit}>
    <div class="muted small">{@render children()}</div>
    {#if confirmWord}
      <div class="field">
        <label for="pp-word">Zur Bestätigung „{confirmWord}“ eingeben</label>
        <input id="pp-word" data-focus class="input" autocomplete="off" spellcheck="false" bind:value={word} />
      </div>
    {/if}
    <div class="field">
      <label for="pp-pw">Passwort</label>
      <input id="pp-pw" data-focus={confirmWord ? undefined : ""} class="input" type="password" autocomplete="current-password" bind:value={password} maxlength="256" />
    </div>
    {#if error}<p class="error-text" role="alert">{error}</p>{/if}
  </form>
  {#snippet footer()}
    <button type="button" class="btn" onclick={() => (open = false)}>Abbrechen</button>
    <button type="submit" form="pw-prompt" class={["btn", { "btn-danger": danger, "btn-primary": !danger }]} disabled={!ready || busy}>
      {#if busy}<Spinner />{/if}
      {action}
    </button>
  {/snippet}
</Modal>
