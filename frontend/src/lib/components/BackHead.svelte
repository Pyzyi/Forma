<script lang="ts">
  import { router } from "../router.svelte";
  import Icon from "./Icon.svelte";

  let { title, sub, icon, color, href = "/" }: { title: string; sub: string; icon: string; color: string; href?: string } = $props();
</script>

<header class="back-head">
  <button class="back" type="button" onclick={() => router.back(href)} aria-label="Zurück"><Icon name="chevronLeft" size={18} /></button>
  <div class="grow">
    <h1 class="title-l">{title}</h1>
    <p class="tiny faint">{sub}</p>
  </div>
  <span style:color><Icon name={icon} size={22} /></span>
</header>

<style>
  .back-head {
    display: flex;
    align-items: center;
    gap: 14px;
    margin-bottom: var(--s-4);
  }
  .back {
    width: 40px;
    height: 40px;
    flex: none;
    display: grid;
    place-items: center;
    border-radius: 12px;
    border: 1px solid var(--line);
    background: var(--fill);
    cursor: pointer;
  }
  .title-l {
    font-size: 23px;
    font-weight: 650;
    letter-spacing: -0.025em;
    line-height: 1.2;
  }
</style>
