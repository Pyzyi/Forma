<script lang="ts">
  import { ApiError, del, get, post } from "../../api";
  import { app } from "../../app.svelte";
  import { calendarDate, relative } from "../../format";
  import { FIELD_LABELS } from "../../labels";
  import type { Connections, SourceState } from "../../types";
  import Icon from "../Icon.svelte";
  import Modal from "../Modal.svelte";
  import Spinner from "../Spinner.svelte";

  let { onchange }: { onchange?: () => void } = $props();

  type Kind = "garmin" | "hevy";
  const META: Record<Kind, { name: string; text: string; color: string }> = {
    garmin: { name: "Garmin Connect", text: "Schlaf, HRV, Ruhepuls, Body Battery, Aktivitäten, Körperdaten", color: "var(--c-hrv)" },
    hevy: { name: "Hevy", text: "Krafttrainings mit Übungen, Sätzen und Gewichten", color: "var(--c-activity)" },
  };

  let conns = $state<Connections | null>(null);
  let dialog = $state<Kind>("garmin");
  let dialogOpen = $state(false);
  let removeKind = $state<Kind>("garmin");
  let removeOpen = $state(false);
  let busy = $state(false);
  let error = $state<string | null>(null);
  let apiKey = $state("");
  const EXPIRY_WARN_S = 14 * 86400;

  async function load() {
    try {
      conns = await get<Connections>("/api/connections");
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Verbindungen konnten nicht geladen werden.", "error");
    }
  }
  $effect(() => {
    void app.dataVersion;
    load();
  });

  function open(kind: Kind) {
    dialog = kind;
    dialogOpen = true;
    error = null;
    apiKey = "";
  }

  async function connect(e: SubmitEvent) {
    e.preventDefault();
    busy = true;
    error = null;
    try {
      if (dialog === "garmin") {
        const res = await post<{ status: "connected"; detected?: string[] }>("/api/connections/garmin", { api_key: apiKey.trim() });
        apiKey = "";
        const detected = res.detected ?? [];
        app.toast(detected.length ? `Garmin verbunden – übernommen: ${detected.map((f) => FIELD_LABELS[f] ?? f).join(", ")}` : "Garmin verbunden", "success");
      } else {
        await post("/api/connections/hevy", { api_key: apiKey.trim() });
        apiKey = "";
        app.toast("Hevy verbunden", "success");
      }
      dialogOpen = false;
      await load();
      onchange?.();
      app.startSync().catch(() => {});
    } catch (err) {
      error = err instanceof ApiError ? err.message : "Verbindung fehlgeschlagen.";
    } finally {
      busy = false;
    }
  }

  async function disconnect(kind: Kind) {
    try {
      await del(`/api/connections/${kind}`);
      removeOpen = false;
      app.toast(`${META[kind].name} getrennt`, "success");
      await load();
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Trennen fehlgeschlagen.", "error");
    }
  }

  function stateOf(s: SourceState): { label: string; tone: "good" | "warn" | "bad" | "off" } {
    if (!s.connected) return { label: "Nicht verbunden", tone: "off" };
    if (s.needs_reauth) return { label: "Neuer Schlüssel nötig", tone: "bad" };
    if (s.last_error) return { label: "Fehler beim letzten Sync", tone: "warn" };
    return { label: "Verbunden", tone: "good" };
  }
</script>

<section class="card">
  <div class="card-head"><h2 class="title">Datenquellen</h2></div>
  {#if !conns}
    <div class="skeleton sk"></div>
  {:else}
    {#each ["garmin", "hevy"] as const as kind (kind)}
      {const s = $derived(conns[kind])}
      {const st = $derived(stateOf(s))}
      <div class="conn">
        <span class="logo" style:color={META[kind].color}><Icon name={kind === "garmin" ? "heart" : "training"} size={20} /></span>
        <div class="info">
          <div class="row name-row">
            <span class="name">{META[kind].name}</span>
            <span class="status {st.tone}"><i></i>{st.label}</span>
          </div>
          <p class="tiny faint">{META[kind].text}</p>
          {#if s.connected}
            <p class="tiny muted">Letzter erfolgreicher Sync: {relative(s.last_success)}</p>
          {/if}
          {#if kind === "garmin" && conns.garmin.connected && conns.garmin.key_expires_at && conns.garmin.key_expires_at - Date.now() / 1000 < EXPIRY_WARN_S}
            <p class="tiny err">API-Schlüssel läuft am {calendarDate(conns.garmin.key_expires_at)} ab – rechtzeitig in Garmin Connect einen neuen erstellen.</p>
          {/if}
          {#if s.last_error}<p class="tiny err">{s.last_error}</p>{/if}
        </div>
        <div class="row act">
          {#if s.connected}
            {#if s.needs_reauth || (kind === "garmin" && conns.garmin.key_expires_at)}
              <button class="btn btn-sm btn-primary" onclick={() => open(kind)}>Neuer Schlüssel</button>
            {/if}
            <button class="btn btn-sm" onclick={() => {
                removeKind = kind;
                removeOpen = true;
              }}>Trennen</button>
          {:else}
            <button class="btn btn-sm btn-primary" onclick={() => open(kind)}>Verbinden</button>
          {/if}
        </div>
      </div>
    {/each}
  {/if}
  <p class="tiny faint foot"><Icon name="lock" size={12} /> API-Schlüssel werden mit AES-256-GCM verschlüsselt gespeichert. Dein Garmin-Passwort braucht Forma nicht.</p>
</section>

<Modal bind:open={dialogOpen} title={dialog === "garmin" ? "Garmin verbinden" : "Hevy verbinden"}>
  <form id="conn-form" class="stack" onsubmit={connect}>
    {#if dialog === "garmin"}
      <ol class="steps small muted">
        <li>In <a href="https://connect.garmin.com/app/settings/personalApiToken" target="_blank" rel="noopener noreferrer">Garmin Connect → Personal API Token</a> anmelden.</li>
        <li>„Create Key“ wählen, die Bedingungen akzeptieren und eine Laufzeit festlegen (30 Tage bis 1 Jahr).</li>
        <li>Den Schlüssel kopieren – Garmin zeigt ihn nur einmal an – und hier einfügen.</li>
      </ol>
      <div class="field">
        <label for="c-gkey">Garmin API-Schlüssel</label>
        <input id="c-gkey" class="input mono" type="password" autocomplete="off" spellcheck="false" maxlength="1024" bind:value={apiKey} />
        <p class="hint">Nur für dich persönlich und nicht-kommerziell nutzbar (Garmin-Bedingungen). Widerrufbar jederzeit in Garmin Connect.</p>
      </div>
    {:else}
      <div class="field">
        <label for="c-key">Hevy API-Key</label>
        <input id="c-key" class="input mono" autocomplete="off" spellcheck="false" maxlength="256" bind:value={apiKey} />
        <p class="hint">Hevy-App: Profil → Einstellungen → Developer API (Hevy Pro).</p>
      </div>
    {/if}
    {#if error}<p class="error-text">{error}</p>{/if}
  </form>
  {#snippet footer()}
    <button type="button" class="btn" onclick={() => (dialogOpen = false)}>Abbrechen</button>
    <button
      type="submit"
      form="conn-form"
      class="btn btn-primary"
      disabled={busy || apiKey.trim().length < (dialog === "garmin" ? 16 : 8)}
    >
      {#if busy}<Spinner />{/if}
      Verbinden
    </button>
  {/snippet}
</Modal>

<Modal bind:open={removeOpen} title="Verbindung trennen?">
  <p class="muted small">Die gespeicherten Zugangsdaten werden gelöscht. Bereits synchronisierte Daten bleiben erhalten, bis du sie unter „Datenschutz“ löschst.</p>
  {#snippet footer()}
    <button class="btn" onclick={() => (removeOpen = false)}>Abbrechen</button>
    <button class="btn btn-danger" onclick={() => disconnect(removeKind)}>Trennen</button>
  {/snippet}
</Modal>

<style>
  .sk {
    height: 160px;
  }
  .steps {
    margin: 0;
    padding-left: 18px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .steps a {
    color: var(--text);
    text-decoration: underline;
    text-underline-offset: 3px;
  }
  .conn {
    display: flex;
    align-items: center;
    gap: 16px;
    padding: 16px 0;
    border-top: 1px solid var(--line);
  }
  .logo {
    flex: none;
    width: 44px;
    height: 44px;
    border-radius: 12px;
    display: grid;
    place-items: center;
    background: var(--fill);
  }
  .info {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .name-row {
    gap: 10px;
    flex-wrap: wrap;
  }
  .name {
    font-weight: 600;
  }
  .status {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    color: var(--text-2);
  }
  .status i {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--text-3);
  }
  .status.good i {
    background: var(--c-good);
  }
  .status.warn i {
    background: var(--c-fair);
  }
  .status.bad i {
    background: var(--c-poor);
  }
  .err {
    color: var(--c-fair);
  }
  .act {
    gap: 8px;
    flex: none;
  }
  .foot {
    display: flex;
    gap: 6px;
    align-items: center;
    padding-top: 14px;
    border-top: 1px solid var(--line);
  }
  @media (max-width: 640px) {
    .conn {
      flex-wrap: wrap;
    }
    .act {
      width: 100%;
      justify-content: flex-end;
    }
  }
</style>
