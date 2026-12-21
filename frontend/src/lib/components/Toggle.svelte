<script lang="ts">
  let {
    checked = $bindable(false),
    label,
    hint = "",
    disabled = false,
    onchange,
  }: { checked?: boolean; label: string; hint?: string; disabled?: boolean; onchange?: (v: boolean) => void } = $props();
  const id = $props.id();
</script>

<div class="toggle-row">
  <div class="text">
    <label for={id} class="lbl">{label}</label>
    {#if hint}<p class="hint">{hint}</p>{/if}
  </div>
  <button
    {id}
    type="button"
    role="switch"
    aria-label={label}
    aria-checked={checked}
    class={["switch", { on: checked }]}
    {disabled}
    onclick={() => {
      const next = !checked;
      checked = next; // the parent may refuse it, so do not read it back
      onchange?.(next);
    }}
  >
    <span class="knob"></span>
  </button>
</div>

<style>
  .toggle-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s-4);
  }
  .text {
    min-width: 0;
  }
  .lbl {
    font-size: 14px;
    font-weight: 550;
  }
  .switch {
    position: relative;
    width: 46px;
    height: 28px;
    flex: none;
    border-radius: 999px;
    border: 0;
    background: var(--fill-2);
    cursor: pointer;
    transition: background 0.2s var(--ease);
  }
  .switch.on {
    background: var(--c-good);
  }
  .switch:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  .knob {
    position: absolute;
    top: 3px;
    left: 3px;
    width: 22px;
    height: 22px;
    border-radius: 50%;
    background: #fff;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.3);
    transition: transform 0.22s var(--ease);
  }
  .on .knob {
    transform: translateX(18px);
  }
</style>
