<script lang="ts">
  import { ApiError, put } from "../api";
  import { app } from "../app.svelte";
  import { INSIGHT_DATA, NUTRITION_DATA, PLAN_DATA } from "../consent";

  /** Asked once: the earlier consent did not cover this data. */
  let { what, onanswer }: { what: "plan" | "nutrition" | "insights"; onanswer: (shared: boolean) => void } = $props();
  const TEXT = {
    plan: {
      label: "Freigabe des Trainingsplans",
      title: "Darf der Coach deinen Trainingsplan kennen?",
      why: "Dann kann er dich gezielt auf die nächste Einheit vorbereiten.",
      data: PLAN_DATA,
      yes: "Der Coach kennt jetzt deinen Trainingsplan",
      no: "Der Trainingsplan bleibt privat",
    },
    nutrition: {
      label: "Freigabe der Ernährung",
      title: "Darf der Coach deine Ernährung kennen?",
      why: "Dann kann er Kalorien und Eiweiß bei seinen Empfehlungen berücksichtigen.",
      data: NUTRITION_DATA,
      yes: "Der Coach kennt jetzt deine Ernährung",
      no: "Deine Ernährung bleibt privat",
    },
    insights: {
      label: "Freigabe der Zusammenhänge",
      title: "Darf der Coach deine Zusammenhänge kennen?",
      why: "Dann kann er berücksichtigen, was bei dir zum Beispiel mit gutem Schlaf einhergeht.",
      data: INSIGHT_DATA,
      yes: "Der Coach kennt jetzt deine Zusammenhänge",
      no: "Deine Zusammenhänge bleiben privat",
    },
  };
  const t = $derived(TEXT[what]);
  let busy = $state(false);

  async function answer(share: boolean) {
    busy = true;
    try {
      await put("/api/settings", { [`ai_share_${what}`]: share });
      app.toast(share ? t.yes : t.no, "success");
      onanswer(share);
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Speichern fehlgeschlagen.", "error");
    } finally {
      busy = false;
    }
  }
</script>

<section class="card ask" aria-label={t.label}>
  <div>
    <h2 class="title">{t.title}</h2>
    <p class="muted small">
      {t.why} Zusätzlich zu den bisherigen Daten geht dafür an denselben KI-Anbieter: {t.data}. Du kannst das jederzeit in den
      Einstellungen ändern (Art. 9 DSGVO).
    </p>
  </div>
  <div class="row buttons">
    <button class="btn" onclick={() => answer(false)} disabled={busy}>Nein, danke</button>
    <button class="btn btn-primary" onclick={() => answer(true)} disabled={busy}>Ich willige ein</button>
  </div>
</section>

<style>
  .ask {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px 24px;
    flex-wrap: wrap;
    margin-bottom: var(--s-4);
  }
  .ask > div:first-child {
    flex: 1 1 340px;
  }
  .title {
    margin-bottom: 4px;
  }
  .buttons {
    gap: 10px;
  }
</style>
