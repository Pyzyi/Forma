<script lang="ts">
  import type { Snippet } from "svelte";
  import Icon from "./Icon.svelte";

  let {
    open = $bindable(false),
    title,
    wide = false,
    children,
    footer,
  }: { open?: boolean; title: string; wide?: boolean; children: Snippet; footer?: Snippet } = $props();

  const uid = $props.id();
  let dialog: HTMLDialogElement | undefined = $state();

  $effect(() => {
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
      dialog.querySelector<HTMLElement>("[data-focus]")?.focus();
    }
    if (!open && dialog.open) dialog.close();
  });
</script>

<dialog
  aria-labelledby={uid}
  bind:this={dialog}
  onclose={() => (open = false)}
  onclick={(e) => {
    if (e.target === dialog) open = false;
  }} class={{ wide }}>
  {#if open}
    <div class="inner">
      <header>
        <h2 class="title" id={uid}>{title}</h2>
        <button class="icon-btn" type="button" aria-label="Schließen" onclick={() => (open = false)}><Icon name="x" /></button>
      </header>
      <div class="body">{@render children()}</div>
      {#if footer}<footer>{@render footer()}</footer>{/if}
    </div>
  {/if}
</dialog>

<style>
  dialog {
    width: min(520px, calc(100vw - 32px));
    max-height: min(86vh, 900px);
    padding: 0;
    border: 1px solid var(--line-strong);
    border-radius: var(--r-xl);
    background: var(--card);
    color: var(--text);
    box-shadow: 0 40px 80px -20px rgba(0, 0, 0, 0.6);
  }
  dialog.wide {
    width: min(820px, calc(100vw - 32px));
  }
  dialog::backdrop {
    background: rgba(0, 0, 0, 0.55);
    backdrop-filter: blur(6px);
  }
  dialog[open] {
    animation: pop 0.22s var(--ease);
  }
  @keyframes pop {
    from {
      opacity: 0;
      transform: translateY(8px) scale(0.985);
    }
  }
  .inner {
    display: flex;
    flex-direction: column;
    max-height: inherit;
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 18px 18px 6px 24px;
  }
  .body {
    padding: 8px 24px 24px;
    overflow-y: auto;
  }
  footer {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 10px;
    padding: 16px 24px;
    border-top: 1px solid var(--line);
  }
</style>
