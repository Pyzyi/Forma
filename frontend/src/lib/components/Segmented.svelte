<script lang="ts" generics="T extends string | number">
  let {
    options,
    value = $bindable(),
    label,
  }: { options: { value: T; label: string }[]; value: T; label: string } = $props();

  /** On a narrow screen the row scrolls: the chosen option is always in view. */
  let root = $state<HTMLDivElement | null>(null);
  $effect(() => {
    void value;
    const on = root?.querySelector<HTMLElement>("[aria-checked=true]");
    if (root && on && root.scrollWidth > root.clientWidth) root.scrollLeft = on.offsetLeft - (root.clientWidth - on.offsetWidth) / 2;
  });

  const KEYS: Record<string, number> = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
  function onkeydown(e: KeyboardEvent) {
    const step = KEYS[e.key];
    if (!step) return;
    e.preventDefault();
    const at = (options.findIndex((o) => o.value === value) + step + options.length) % options.length;
    value = options[at].value;
    root?.querySelectorAll("button")[at]?.focus();
  }
</script>

<div bind:this={root} class="seg" role="radiogroup" aria-label={label}>
  {#each options as opt, i (opt.value)}
    <button
      type="button"
      role="radio"
      aria-checked={value === opt.value}
      tabindex={value === opt.value || (i === 0 && !options.some((o) => o.value === value)) ? 0 : -1}
      {onkeydown}
      onclick={() => (value = opt.value)} class={{ active: value === opt.value }}>{opt.label}</button
    >
  {/each}
</div>

<style>
  .seg {
    position: relative;
    display: inline-flex;
    padding: 3px;
    border-radius: 999px;
    background: var(--fill);
    border: 1px solid var(--line);
    gap: 2px;
    flex-wrap: nowrap;
    max-width: 100%;
    overflow-x: auto;
    scrollbar-width: none;
  }
  button {
    flex: none;
    height: 30px;
    min-width: 40px;
    padding: 0 14px;
    border: 0;
    border-radius: 999px;
    background: transparent;
    color: var(--text-2);
    font-size: 13px;
    font-weight: 550;
    cursor: pointer;
    transition: background 0.2s var(--ease), color 0.2s;
    white-space: nowrap;
  }
  button:hover {
    color: var(--text);
  }
  .active {
    background: var(--card-strong);
    color: var(--text);
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.25), 0 0 0 1px var(--line);
  }
</style>
