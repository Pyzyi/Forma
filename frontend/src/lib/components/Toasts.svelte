<script lang="ts">
  import { app } from "../app.svelte";
  import Icon from "./Icon.svelte";
</script>

<div class="toasts" aria-live="polite">
  {#each app.toasts as t (t.id)}
    <div class="toast {t.kind}">
      <Icon name={t.kind === "error" ? "alert" : t.kind === "success" ? "check" : "info"} size={16} />
      <span>{t.text}</span>
    </div>
  {/each}
</div>

<style>
  .toasts {
    position: fixed;
    bottom: 24px;
    left: 50%;
    transform: translateX(-50%);
    display: flex;
    flex-direction: column;
    gap: 8px;
    z-index: 100;
    pointer-events: none;
    width: max-content;
    max-width: calc(100vw - 32px);
  }
  .toast {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 16px;
    border-radius: 999px;
    background: var(--card-strong);
    border: 1px solid var(--line-strong);
    box-shadow: 0 16px 40px -12px rgba(0, 0, 0, 0.6);
    font-size: 13.5px;
    font-weight: 500;
    animation: fade-up 0.3s var(--ease);
  }
  .success :global(svg) {
    color: var(--good-text);
  }
  .error :global(svg) {
    color: var(--poor-text);
  }
  @media (max-width: 860px) {
    .toasts {
      bottom: 96px;
    }
  }
</style>
