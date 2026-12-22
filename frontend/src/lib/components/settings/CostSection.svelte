<script lang="ts">
  import { ApiError, get } from "../../api";
  import { usd } from "../../format";
  import type { AiCosts } from "../../types";
  import Chart from "../Chart.svelte";

  let costs = $state<AiCosts | null>(null);
  let failed = $state<string | null>(null);

  $effect(() => {
    get<AiCosts>("/api/ai/costs").then(
      (c) => (costs = c),
      (e) => (failed = e instanceof ApiError ? e.message : "Kosten konnten nicht geladen werden."),
    );
  });

  const RESET = { daily: "pro Tag", weekly: "pro Woche", monthly: "pro Monat" } as const;
  const a = $derived(costs?.account ?? null);
  const used = $derived(a?.limit ? Math.min(100, Math.max(0, (((a.limit_remaining ?? a.limit) - a.limit) / -a.limit) * 100)) : null);
  const requests = $derived(costs ? costs.month.chat.requests + costs.month.brief.requests + costs.month.labs.requests : 0);
  const spent = $derived(costs ? costs.month.chat.usd + costs.month.brief.usd + costs.month.labs.usd : 0);
</script>

<section class="card">
  <div class="card-head"><h2 class="title">KI-Kosten</h2><span class="tiny faint">in US-Dollar</span></div>
  {#if failed}
    <p class="error-text">{failed}</p>
  {:else if !costs}
    <div class="skeleton sk"></div>
  {:else}
    {#if costs.error}<p class="error-text">{costs.error} Die Kontostände fehlen deshalb gerade.</p>{/if}
    {#if a}
      <p class="eyebrow">Dieser Monat</p>
      <p class="big num">{usd(a.month)}</p>
      {#if used !== null}
        <div class="limit" role="img" aria-label={`${Math.round(used)} Prozent des Limits verbraucht`}><span style:width={`${used}%`} class={{ high: used >= 90 }}></span></div>
        <p class="tiny faint">{Math.round(used)} % von deinem Limit {usd(a.limit)}{a.limit_reset ? ` ${RESET[a.limit_reset]}` : ""} bei OpenRouter</p>
      {/if}
      <div class="stats">
        {#each [["Heute", a.day], ["Diese Woche", a.week], ["Gesamt", a.total], ["Ø pro Anfrage", requests ? spent / requests : null]] as const as [label, value] (label)}
          <div class="stat"><p class="eyebrow">{label}</p><p class="value num">{usd(value)}</p></div>
        {/each}
      </div>
    {/if}
    {#if costs.recorded}
      <h3 class="small strong">Letzte 30 Tage</h3>
      <Chart values={costs.per_day.map((v) => v * 100)} labels={costs.days} color="var(--c-load)" kind="bar" unit="Cent" digits={2} height={150} zeroBased />
      <ul>
        <li><span class="grow muted">Coach-Chat · {costs.month.chat.requests} {costs.month.chat.requests === 1 ? "Antwort" : "Antworten"}</span><strong class="num">{usd(costs.month.chat.usd)}</strong></li>
        <li><span class="grow muted">Tagesbriefing · {costs.month.brief.requests} ×</span><strong class="num">{usd(costs.month.brief.usd)}</strong></li>
        {#if costs.month.labs.requests}<li><span class="grow muted">Laborbefunde · {costs.month.labs.requests} ×</span><strong class="num">{usd(costs.month.labs.usd)}</strong></li>{/if}
      </ul>
    {:else}
      <p class="muted small">Diagramm und Aufteilung erscheinen nach der ersten Anfrage an den Coach.</p>
    {/if}
    <p class="tiny faint foot">Die Kontostände kommen von OpenRouter und gelten für den ganzen Schlüssel (Tage nach UTC). Diagramm und Aufteilung zählt Forma selbst; abgebrochene Antworten fehlen dort.</p>
  {/if}
</section>

<style>
  section {
    margin-top: var(--s-4);
  }
  .sk {
    height: 220px;
  }
  .big {
    font-size: 36px;
    font-weight: 700;
    letter-spacing: -0.035em;
    line-height: 1.2;
  }
  .limit {
    height: 8px;
    margin: 12px 0 8px;
    border-radius: 4px;
    background: var(--fill-2);
    overflow: hidden;
  }
  .limit span {
    display: block;
    height: 100%;
    border-radius: 4px;
    background: var(--c-load);
  }
  .limit .high {
    background: var(--c-poor);
  }
  .stats {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
    gap: var(--s-3);
    margin: var(--s-4) 0;
  }
  .stat {
    padding: 11px 14px;
    border-radius: var(--r-md);
    background: var(--fill);
  }
  .value {
    font-size: 20px;
    font-weight: 650;
    letter-spacing: -0.02em;
  }
  .strong {
    font-weight: 600;
    margin-bottom: 8px;
  }
  ul {
    list-style: none;
    margin: 12px 0 0;
    padding: 0;
    font-size: 14px;
  }
  li {
    display: flex;
    gap: 12px;
    padding: 8px 0;
    border-top: 1px solid var(--line);
  }
  .foot {
    margin-top: 10px;
  }
  @media (max-width: 640px) {
    .stats {
      grid-template-columns: 1fr 1fr;
    }
  }
</style>
