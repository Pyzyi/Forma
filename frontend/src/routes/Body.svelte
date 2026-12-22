<script lang="ts">
  import { ApiError, get } from "../lib/api";
  import { app } from "../lib/app.svelte";
  import { router } from "../lib/router.svelte";
  import type { BodyData, LabData } from "../lib/types";
  import Labs from "../lib/components/body/Labs.svelte";
  import Measures from "../lib/components/body/Measures.svelte";
  import Nutrition from "../lib/components/body/Nutrition.svelte";
  import Overview from "../lib/components/body/Overview.svelte";
  import Segmented from "../lib/components/Segmented.svelte";

  const TABS = ["overview", "measures", "nutrition", "labs"] as const;
  type Tab = (typeof TABS)[number];
  const tab = $derived<Tab>(TABS.find((t) => t === router.query.get("tab")) ?? "overview");
  const show = (t: Tab) => router.go(t === "overview" ? "/body" : `/body?tab=${t}`, true);

  let range = $state(180);
  let body = $state.raw<BodyData | null>(null);
  let labs = $state.raw<LabData | null>(null);
  let error = $state<string | null>(null);

  let seq = 0;
  async function load() {
    const id = ++seq;
    try {
      const [b, l] = await Promise.all([get<BodyData>(`/api/body?days=${range}`), get<LabData>("/api/labs")]);
      if (id !== seq) return;
      body = b;
      labs = l;
      error = null;
    } catch (e) {
      if (id === seq) error = e instanceof ApiError ? e.message : "Daten konnten nicht geladen werden.";
    }
  }
  $effect(() => {
    void app.dataVersion;
    void range;
    load();
  });
</script>

<div class="page">
  <header class="page-head">
    <div>
      <p class="eyebrow">Maße, Ernährung und Blutwerte</p>
      <h1 class="title-xl">Körper</h1>
    </div>
    <Segmented
      label="Ansicht"
      bind:value={() => tab, show}
      options={[
        { value: "overview", label: "Übersicht" },
        { value: "measures", label: "Maße" },
        { value: "nutrition", label: "Ernährung" },
        { value: "labs", label: "Blutwerte" },
      ]}
    />
  </header>

  {#if error}<div class="card error"><p class="error-text">{error}</p></div>{/if}
  {#if tab === "nutrition"}
    <Nutrition />
  {:else if !body || !labs}
    {#if !error}<div class="skeleton sk"></div>{/if}
  {:else if tab === "overview"}
    <Overview {body} {labs} bind:range onchange={load} />
  {:else if tab === "measures"}
    <Measures {body} bind:range onchange={load} />
  {:else}
    <Labs {labs} onchange={load} />
  {/if}
</div>

<style>
  .error {
    margin-bottom: var(--s-4);
  }
  .sk {
    height: 420px;
  }
  @media (max-width: 860px) {
    .page-head {
      flex-direction: column;
      align-items: stretch;
    }
  }
</style>
