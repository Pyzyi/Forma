<script lang="ts">
  import { ApiError, del, get, post, put } from "../../api";
  import { app } from "../../app.svelte";
  import { n } from "../../format";
  import type { AiModel, Connections, Settings } from "../../types";
  import Icon from "../Icon.svelte";
  import Modal from "../Modal.svelte";
  import Spinner from "../Spinner.svelte";
  import Toggle from "../Toggle.svelte";

  let { settings = $bindable() }: { settings: Settings } = $props();

  let connected = $state<boolean | null>(null);
  let models = $state<AiModel[]>([]);
  let apiKey = $state("");
  let busy = $state(false);
  let removeOpen = $state(false);

  async function load() {
    try {
      connected = (await get<Connections>("/api/connections")).openrouter.connected;
      if (connected) models = (await get<{ models: AiModel[] }>("/api/ai/models")).models;
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "KI-Status konnte nicht geladen werden.", "error");
    }
  }
  $effect(() => {
    load();
  });

  async function update(patch: Partial<Settings>, message = "Gespeichert") {
    try {
      settings = await put<Settings>("/api/settings", patch);
      app.toast(message, "success");
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Speichern fehlgeschlagen.", "error");
    }
  }

  async function connect(e: SubmitEvent) {
    e.preventDefault();
    busy = true;
    try {
      const res = await post<{ models: AiModel[] }>("/api/connections/openrouter", { api_key: apiKey.trim() });
      apiKey = "";
      models = res.models;
      connected = true;
      settings = await get<Settings>("/api/settings");
      app.toast("OpenRouter verbunden", "success");
    } catch (err) {
      app.toast(err instanceof ApiError ? err.message : "Verbindung fehlgeschlagen.", "error");
    } finally {
      busy = false;
    }
  }

  async function disconnect() {
    try {
      await del("/api/connections/openrouter");
      connected = false;
      removeOpen = false;
      app.toast("OpenRouter getrennt – der Schlüssel wurde gelöscht", "success");
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Trennen fehlgeschlagen.", "error");
    }
  }

  const ctxLabel = (m: AiModel) => (m.context_length ? `${Math.round(m.context_length / 1000)}k Kontext` : "Kontext unbekannt");
  const current = $derived(models.find((m) => m.id === settings.ai_model));
  const consentDate = $derived(settings.ai_consent_at ? new Date(settings.ai_consent_at * 1000).toLocaleString("de-DE") : null);
</script>

<section class="card">
  <div class="card-head">
    <h2 class="title">KI-Anbieter</h2>
    {#if connected}<span class="pill ok"><Icon name="check" size={12} /> OpenRouter verbunden</span>{/if}
  </div>

  {#if connected === null}
    <div class="skeleton sk"></div>
  {:else if !connected}
    <form class="stack" onsubmit={connect}>
      <p class="muted small">Der Coach nutzt Mistral-Modelle über OpenRouter. Lege unter openrouter.ai einen API-Schlüssel an und füge ihn hier ein. Er wird verschlüsselt gespeichert.</p>
      <div class="field">
        <label for="or-key">OpenRouter API-Key</label>
        <div class="row gap">
          <input id="or-key" class="input mono" autocomplete="off" spellcheck="false" placeholder="sk-or-v1-…" maxlength="256" bind:value={apiKey} />
          <button class="btn btn-primary" disabled={busy || apiKey.trim().length < 8}>{#if busy}<Spinner />{/if} Verbinden</button>
        </div>
      </div>
    </form>
  {:else}
    <div class="field">
      <label for="ai-model">Modell</label>
      <select id="ai-model" class="select" value={settings.ai_model ?? ""} onchange={(e) => update({ ai_model: e.currentTarget.value }, "Modell gewechselt")}>
        {#if !models.length}<option value={settings.ai_model ?? ""}>{settings.ai_model ?? "–"}</option>{/if}
        {#each models as m (m.id)}<option value={m.id}>{m.name}</option>{/each}
      </select>
      {#if current}
        <p class="hint">
          {ctxLabel(current)} · {n(current.price_in, 2)} $ / {n(current.price_out, 2)} $ pro 1 Mio. Tokens (Ein-/Ausgabe)
        </p>
      {/if}
    </div>
    <div class="row end">
      <button class="btn btn-sm btn-ghost" onclick={() => (removeOpen = true)}>Schlüssel entfernen</button>
    </div>
  {/if}
</section>

<section class="card">
  <div class="card-head"><h2 class="title">Datenschutz der KI</h2></div>
  <div class="stack">
    <Toggle checked={settings.ai_zdr} label="Zero Data Retention erzwingen" hint="Nur Endpunkte, die Anfragen weder speichern noch zum Training verwenden." onchange={(v) => update({ ai_zdr: v })} />
    <hr class="divider" />
    <Toggle checked={settings.ai_only_mistral} label="Nur Mistral AI als Anbieter" hint="Keine Weiterleitung an Drittanbieter-Hosts; ohne Fallback." onchange={(v) => update({ ai_only_mistral: v })} />
    <hr class="divider" />
    <Toggle
      checked={settings.ai_consent}
      label="Einwilligung zur Übermittlung (Art. 9 DSGVO)"
      hint={settings.ai_consent
        ? `Erteilt am ${consentDate}. Widerruf jederzeit möglich – der Coach ist dann deaktiviert.`
        : "Übermittelt werden: Alter, Körper- und Trainingsprofil, Tageswerte der letzten 14 Tage (Schlaf, HRV, Ruhepuls, Stress, Schritte), die letzten Einheiten mit Übungen und Gewichten sowie deine Chatnachrichten – ohne Namen, Geburtsdatum oder Kennungen."}
      onchange={(v) => update({ ai_consent: v }, v ? "Einwilligung erteilt" : "Einwilligung widerrufen")}
    />
  </div>
</section>

<Modal bind:open={removeOpen} title="OpenRouter-Schlüssel entfernen?">
  <p class="muted small">Der Schlüssel wird gelöscht und der Coach deaktiviert. Der Chatverlauf bleibt erhalten.</p>
  {#snippet footer()}
    <button class="btn" onclick={() => (removeOpen = false)}>Abbrechen</button>
    <button class="btn btn-danger" onclick={disconnect}>Entfernen</button>
  {/snippet}
</Modal>

<style>
  .sk {
    height: 90px;
  }
  .ok {
    color: var(--c-good);
  }
  .gap {
    gap: 10px;
  }
  .gap .input {
    flex: 1;
  }
  .end {
    justify-content: flex-end;
    margin-top: 8px;
  }
  section + section {
    margin-top: var(--s-4);
  }
</style>
