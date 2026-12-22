<script lang="ts">
  import ErrorCard from "./ErrorCard.svelte";
  import { ApiError, get } from "../api";
  import { app } from "../app.svelte";
  import type { InsightData, Insight } from "../types";
  import ShareConsent from "./ShareConsent.svelte";

  let data = $state<InsightData | null>(null);
  let error = $state<string | null>(null);
  let ask = $state(false);
  let answered = false;

  async function load() {
    try {
      const [d, coach] = await Promise.all([get<InsightData>("/api/insights"), get<{ ask_insights: boolean }>("/api/coach/status").catch(() => null)]);
      data = d;
      ask = !answered && (coach?.ask_insights ?? false);
      error = null;
    } catch (e) {
      error = e instanceof ApiError ? e.message : "Die Zusammenhänge konnten nicht geladen werden.";
    }
  }
  $effect(() => {
    void app.dataVersion;
    load();
  });

  /** Bars start at zero, so a small difference also looks small. */
  const signed = (x: Insight) => x.low.value < 0 || x.high.value < 0;
  function width(x: Insight, side: "low" | "high"): number {
    const top = Math.max(Math.abs(x.low.value), Math.abs(x.high.value));
    return top ? (Math.abs(x[side].value) / top) * 100 : 0;
  }
</script>

{#if error}
  <ErrorCard message={error} onretry={load} />
{:else if !data}
  <div class="grid two">{#each [0, 1] as i (i)}<div class="skeleton sk"></div>{/each}</div>
{:else}
  {#if ask}<ShareConsent what="insights" onanswer={() => { answered = true; ask = false; }} />{/if}
  <p class="muted intro">
    Forma prüft {data.found.length + data.none.length + data.waiting.length} feste Fragen an deinen Daten der letzten 12 Monate. Langsame Trends und
    dein Wochenrhythmus sind herausgerechnet. Gezeigt wird nur, was sich deutlich vom Zufall abhebt.
  </p>

  {#if data.found.length}
    <div class="grid two">
      {#each data.found as x (x.key)}
        <section class="card item" aria-label={x.title}>
          <div class="head">
            <h2 class="title">{x.title}</h2>
            <span class="grade">{x.grade}</span>
          </div>
          <p class="small muted">{x.result}, im Schnitt</p>
          <div class="bars">
            {#each ["high", "low"] as const as side (side)}
              <div class="tiny line"><span class="muted">{x[side].label}</span><strong class="num">{x[side].shown}</strong></div>
              <div class={["track", { signed: signed(x) }]} aria-hidden="true">
                <div class={["fill", side, { minus: x[side].value < 0 }]} style:width="{width(x, side) / (signed(x) ? 2 : 1)}%"></div>
              </div>
            {/each}
          </div>
          <p class="tiny faint">{x.days} Tage verglichen</p>
        </section>
      {/each}
    </div>
  {:else}
    <section class="card empty">
      <h2 class="title">Noch kein klarer Zusammenhang</h2>
      <p class="muted small">
        {data.none.length ? "In deinen bisherigen Daten hebt sich nichts deutlich vom Zufall ab. Das ist ein ehrliches Ergebnis und kann sich mit mehr Tagen ändern." : "Dafür braucht Forma mindestens 30 bis 45 Tage mit passenden Werten."}
      </p>
    </section>
  {/if}

  <section class="card note">
    <h2 class="title">So liest du das</h2>
    <p class="small muted">
      Verglichen werden die Drittel deiner Tage mit den höchsten und den niedrigsten Werten, gemessen an dem, was für dich zu der Zeit und an
      diesem Wochentag üblich war. Die Durchschnitte sind um beides bereinigt. Ein
      Zusammenhang ist keine Ursache: Hinter beidem kann etwas Drittes stecken, etwa Urlaub, Schichtarbeit oder eine Erkältung. Einzelne Funde können trotz
      strenger Prüfung Zufall sein, vor allem in den ersten Monaten. Blutwerte und Umfänge fehlen hier
      bewusst, denn wenige Messungen im Jahr reichen dafür nicht aus.
    </p>
  </section>

  {#if data.none.length}
    <details class="card more">
      <summary>Geprüft, kein klarer Zusammenhang ({data.none.length})</summary>
      <ul>{#each data.none as x (x.key)}<li><span>{x.title}</span><span class="faint num">{x.days} Tage</span></li>{/each}</ul>
    </details>
  {/if}
  {#if data.waiting.length}
    <details class="card more">
      <summary>Noch zu wenig Daten ({data.waiting.length})</summary>
      <ul>{#each data.waiting as x (x.key)}<li><span>{x.title}</span><span class="faint num">{x.days} von {x.needed} Tagen</span></li>{/each}</ul>
    </details>
  {/if}
{/if}

<style>
  .two {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .sk {
    height: 230px;
  }
  .intro {
    margin-bottom: var(--s-4);
    max-width: 72ch;
  }
  .item {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 12px;
  }
  .grade {
    font-size: 12px;
    font-weight: 600;
    padding: 4px 9px;
    border-radius: 999px;
    background: var(--fill);
    color: var(--text-2);
  }
  .bars {
    display: grid;
    gap: 6px;
    margin-top: auto;
  }
  .line {
    display: flex;
    justify-content: space-between;
    gap: 12px;
  }
  .track {
    height: 8px;
    border-radius: 4px;
    background: var(--fill);
    margin-bottom: 6px;
  }
  .fill {
    height: 100%;
    border-radius: 4px;
    background: var(--c-hrv);
  }
  /* Values around zero: the bar starts in the middle. */
  .track.signed {
    background: linear-gradient(var(--text-3), var(--text-3)) center / 1px 100% no-repeat var(--fill);
  }
  .signed .fill {
    margin-left: 50%;
  }
  .signed .fill.minus {
    margin-left: 0;
    position: relative;
    left: 50%;
    transform: translateX(-100%);
  }
  .fill.low {
    opacity: 0.45;
  }
  .empty,
  .note,
  .more {
    margin-top: var(--s-4);
  }
  .empty .title,
  .note .title {
    margin-bottom: 6px;
  }
  .note p {
    max-width: 80ch;
  }
  summary {
    cursor: pointer;
    font-weight: 600;
  }
  ul {
    list-style: none;
    margin: 12px 0 0;
    padding: 0;
  }
  li {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 0;
    border-top: 1px solid var(--line);
    font-size: 14px;
  }
  @media (max-width: 960px) {
    .two {
      grid-template-columns: 1fr;
    }
  }
</style>
