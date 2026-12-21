<script lang="ts">
  import { ApiError, del, get, post } from "../../api";
  import { app } from "../../app.svelte";
  import { relative } from "../../format";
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
  let email = $state("");
  let password = $state("");
  let ticket = $state<string | null>(null);
  let code = $state("");
  let apiKey = $state("");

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
    email = password = code = apiKey = "";
    ticket = null;
  }

  async function connect(e: SubmitEvent) {
    e.preventDefault();
    busy = true;
    error = null;
    try {
      if (dialog === "garmin") {
        type GarminResult = { status: "connected" | "mfa_required"; ticket?: string; detected?: string[] };
        const res = ticket
          ? await post<GarminResult>("/api/connections/garmin/mfa", { ticket, code: code.trim() })
          : await post<GarminResult>("/api/connections/garmin", { email: email.trim(), password });
        password = "";
        if (res.status === "mfa_required" && res.ticket) {
          ticket = res.ticket;
          return;
        }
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
    if (s.needs_reauth) return { label: "Neu anmelden", tone: "bad" };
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
          {#if s.last_error}<p class="tiny err">{s.last_error}</p>{/if}
        </div>
        <div class="row act">
          {#if s.connected}
            {#if s.needs_reauth}<button class="btn btn-sm btn-primary" onclick={() => open(kind)}>Neu anmelden</button>{/if}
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
  <p class="tiny faint foot"><Icon name="lock" size={12} /> Zugangsdaten werden mit AES-256-GCM verschlüsselt gespeichert. Das Garmin-Passwort wird nie gespeichert – nur die Sitzungstoken.</p>
</section>

<Modal bind:open={dialogOpen} title={dialog === "garmin" ? "Garmin verbinden" : "Hevy verbinden"}>
  <form id="conn-form" class="stack" onsubmit={connect}>
    {#if dialog === "garmin"}
      {#if ticket}
        <div class="field">
          <label for="c-mfa">Bestätigungscode</label>
          <input id="c-mfa" class="input mono" inputmode="numeric" autocomplete="one-time-code" maxlength="10" bind:value={code} />
          <p class="hint">Garmin hat dir einen Code per E-Mail oder App gesendet.</p>
        </div>
      {:else}
        <p class="muted small">Einmalige Anmeldung. Danach werden nur verschlüsselte Zugriffstoken gespeichert.</p>
        <div class="field">
          <label for="c-mail">Garmin-E-Mail</label>
          <input id="c-mail" class="input" type="email" autocomplete="off" maxlength="254" bind:value={email} />
        </div>
        <div class="field">
          <label for="c-pw">Garmin-Passwort</label>
          <input id="c-pw" class="input" type="password" autocomplete="off" maxlength="256" bind:value={password} />
        </div>
      {/if}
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
      disabled={busy || (dialog === "garmin" ? (ticket ? code.length < 4 : !email || !password) : apiKey.trim().length < 8)}
    >
      {#if busy}<Spinner />{/if}
      {ticket ? "Bestätigen" : "Verbinden"}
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
