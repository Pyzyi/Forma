<script lang="ts">
  import { ApiError, del, get, post, put } from "../../api";
  import { app } from "../../app.svelte";
  import { INSIGHT_DATA, NOT_SHARED, NUTRITION_DATA, PLAN_DATA, SHARED_DATA, recipients } from "../../consent";
  import { n } from "../../format";
  import type { AiModel, Connections, Settings } from "../../types";
  import Icon from "../Icon.svelte";
  import CostSection from "./CostSection.svelte";
  import InsecureNotice from "../InsecureNotice.svelte";
  import Modal from "../Modal.svelte";
  import SharedData from "../SharedData.svelte";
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

  // Consent covers the recipients it was given for. Loosening a restriction
  // widens them, so it needs a new confirmation (the server insists on it, too).
  let loosen = $state<"ai_zdr" | "ai_only_mistral" | null>(null);
  let loosenOpen = $state(false);

  function setPrivacy(field: "ai_zdr" | "ai_only_mistral", value: boolean) {
    if (!value && settings.ai_consent) {
      loosen = field;
      loosenOpen = true;
    } else update({ [field]: value });
  }

  async function confirmLoosen() {
    if (loosen) await update({ [loosen]: false, ai_consent: true });
    loosenOpen = false;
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
  // Before the first consent the text below covers all of them, so agreeing includes them.
  const plan = $derived(settings.ai_share_plan ?? !settings.ai_consent);
  const nutrition = $derived(settings.ai_share_nutrition ?? !settings.ai_consent);
  const insights = $derived(settings.ai_share_insights ?? !settings.ai_consent);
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
      <InsecureNotice />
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
    <Toggle bind:checked={() => settings.ai_zdr, () => {}} label="Zero Data Retention erzwingen" hint="Nur Endpunkte, die Anfragen weder speichern noch zum Training verwenden." onchange={(v) => setPrivacy("ai_zdr", v)} />
    <hr class="divider" />
    <Toggle bind:checked={() => settings.ai_only_mistral, () => {}} label="Nur Mistral AI als Anbieter" hint="Keine Weiterleitung an Drittanbieter-Hosts; ohne Fallback." onchange={(v) => setPrivacy("ai_only_mistral", v)} />
    <hr class="divider" />
    <Toggle
      bind:checked={() => settings.ai_consent, () => {}}
      label="Einwilligung zur Übermittlung (Art. 9 DSGVO)"
      hint={settings.ai_consent
        ? `Erteilt am ${consentDate}. Widerruf jederzeit möglich – der Coach ist dann deaktiviert.`
        : "Der Coach bleibt deaktiviert, bis du einwilligst."}
      onchange={(v) => update(v ? { ai_consent: true, ai_share_plan: plan, ai_share_nutrition: nutrition, ai_share_insights: insights } : { ai_consent: false }, v ? "Einwilligung erteilt" : "Einwilligung widerrufen")}
    />
    <hr class="divider" />
    <Toggle
      bind:checked={() => plan, () => {}}
      label="Trainingsplan einbeziehen"
      hint="Der Coach kennt dann deine nächsten Einheiten mit Übungen und Gewichten und kann dich gezielt darauf vorbereiten. Beim Ausschalten gehen auch bisherige Chatnachrichten nicht mehr mit."
      onchange={(v) => update({ ai_share_plan: v })}
    />
    <hr class="divider" />
    <Toggle
      bind:checked={() => nutrition, () => {}}
      label="Ernährung einbeziehen"
      hint="Der Coach kennt dann deine Durchschnitte bei Kalorien und Makronährstoffen, keine einzelnen Mahlzeiten. Beim Ausschalten gehen auch bisherige Chatnachrichten nicht mehr mit."
      onchange={(v) => update({ ai_share_nutrition: v })}
    />
    <hr class="divider" />
    <Toggle
      bind:checked={() => insights, () => {}}
      label="Zusammenhänge einbeziehen"
      hint="Der Coach kennt dann, was in deinen Daten zusammenhängt, zum Beispiel Schlaf und Stress. Beim Ausschalten gehen auch bisherige Chatnachrichten nicht mehr mit."
      onchange={(v) => update({ ai_share_insights: v })}
    />
    <hr class="divider" />
    <p class="hint">Übermittelt werden an {recipients(settings.ai_only_mistral, settings.ai_zdr)}: {SHARED_DATA}{plan ? `; ${PLAN_DATA}` : ""}{nutrition ? `; ${NUTRITION_DATA}` : ""}{insights ? `; ${INSIGHT_DATA}` : ""}. {NOT_SHARED}</p>
    <div><SharedData /></div>
  </div>
</section>

{#if connected}<CostSection />{/if}

<Modal bind:open={loosenOpen} title="Einwilligung erweitern?">
  <p class="muted small">
    Deine Einwilligung gilt bisher für {recipients(settings.ai_only_mistral, settings.ai_zdr)}. Mit dieser Änderung gehen deine Gesundheitsdaten an
    {recipients(loosen === "ai_only_mistral" ? false : settings.ai_only_mistral, loosen === "ai_zdr" ? false : settings.ai_zdr)}.
  </p>
  {#snippet footer()}
    <button class="btn" onclick={() => (loosenOpen = false)}>Abbrechen</button>
    <button class="btn btn-danger" onclick={confirmLoosen}>Ich willige ein</button>
  {/snippet}
</Modal>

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
    color: var(--good-text);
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
