<script lang="ts">
  import { ApiError, put } from "../api";
  import { app } from "../app.svelte";
  import { PLAN_DATA } from "../consent";

  /** Asked once: the earlier consent did not cover the training plan. */
  let { onanswer }: { onanswer: (shared: boolean) => void } = $props();
  let busy = $state(false);

  async function answer(share: boolean) {
    busy = true;
    try {
      await put("/api/settings", { ai_share_plan: share });
      app.toast(share ? "Der Coach kennt jetzt deinen Trainingsplan" : "Der Trainingsplan bleibt privat", "success");
      onanswer(share);
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Speichern fehlgeschlagen.", "error");
    } finally {
      busy = false;
    }
  }
</script>

<section class="card ask" aria-label="Freigabe des Trainingsplans">
  <div>
    <h2 class="title">Darf der Coach deinen Trainingsplan kennen?</h2>
    <p class="muted small">
      Dann kann er dich gezielt auf die nächste Einheit vorbereiten. Zusätzlich zu den bisherigen Daten geht dafür an denselben KI-Anbieter: {PLAN_DATA}. Du kannst das jederzeit in den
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
