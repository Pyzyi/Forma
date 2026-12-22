<script lang="ts">
  import { ApiError, download, get, post, put, setCsrf } from "../../api";
  import { app } from "../../app.svelte";
  import type { Settings } from "../../types";
  import Icon from "../Icon.svelte";
  import Modal from "../Modal.svelte";
  import PasswordPrompt from "../PasswordPrompt.svelte";

  let { settings = $bindable() }: { settings: Settings } = $props();

  type Event = { ts: number; event: string; detail: string | null };

  const RETENTION = [
    { value: 365, label: "1 Jahr" },
    { value: 730, label: "2 Jahre" },
    { value: 1825, label: "5 Jahre" },
    { value: 0, label: "Unbegrenzt" },
  ];

  const EVENT_LABELS: Record<string, string> = {
    "auth.login": "Anmeldung",
    "auth.login_failed": "Fehlgeschlagene Anmeldung",
    "auth.logout": "Abmeldung",
    "setup.account_created": "Instanz eingerichtet",
    "setup.code_rejected": "Falscher Setup-Code",
    "sync.manual": "Manuelle Synchronisation",
    "auth.password_changed": "Passwort geändert",
    "privacy.confirm_failed": "Falsches Passwort bei Export oder Löschung",
    "auth.password_change_failed": "Passwortänderung fehlgeschlagen",
    "auth.session_revoked": "Sitzung abgemeldet",
    "auth.sessions_revoked": "Andere Sitzungen abgemeldet",
    "privacy.export": "Datenexport",
    "privacy.health_data_erased": "Gesundheitsdaten gelöscht",
    "privacy.ai_consent_given": "KI-Einwilligung erteilt",
    "privacy.ai_consent_withdrawn": "KI-Einwilligung widerrufen",
    "privacy.ai_plan_shared": "Trainingsplan für den KI-Coach freigegeben",
    "privacy.ai_plan_withheld": "Trainingsplan nicht an den KI-Coach",
    "privacy.ai_nutrition_shared": "Ernährung für den KI-Coach freigegeben",
    "privacy.ai_nutrition_withheld": "Ernährung nicht an den KI-Coach",
    "privacy.ai_insights_shared": "Zusammenhänge für den KI-Coach freigegeben",
    "privacy.ai_insights_withheld": "Zusammenhänge nicht an den KI-Coach",
    "nutrition.imported": "Ernährungsdaten importiert",
    "nutrition.deleted": "Ernährungsimport gelöscht",
    "plan.updated": "Trainingsplan gespeichert",
    "plan.deleted": "Trainingsplan gelöscht",
    "body.saved": "Körpermessung gespeichert",
    "body.deleted": "Körpermessung gelöscht",
    "labs.read": "Laborbefund ausgelesen",
    "labs.saved": "Laborbefund gespeichert",
    "labs.deleted": "Laborbefund gelöscht",
    "privacy.labs_pictures_sent": "Bildausschnitte eines Befunds an die KI gesendet",
    "privacy.labs_lines_sent": "Zeilen eines Befunds an die KI gesendet",
    "retention.purge": "Aufbewahrungsfrist angewendet",
    "settings.updated": "Einstellungen geändert",
    "profile.updated": "Profil geändert",
    "onboarding.completed": "Einrichtung abgeschlossen",
    "coach.history_cleared": "Coach-Verlauf gelöscht",
  };

  let exportOpen = $state(false);
  let eraseHealthOpen = $state(false);
  let eraseAllOpen = $state(false);
  let keyNotice = $state(false);
  let events = $state<Event[] | null>(null);
  let showAll = $state(false);

  const loadAudit = () => get<{ events: Event[] }>("/api/privacy/audit").then((r) => (events = r.events), () => (events = []));
  $effect(() => {
    loadAudit();
  });

  function label(ev: string): string {
    if (EVENT_LABELS[ev]) return EVENT_LABELS[ev];
    const m = /^connection\.(\w+?)_(connected|disconnected|failed)$/.exec(ev);
    if (m) {
      const name = { garmin: "Garmin", hevy: "Hevy", openrouter: "OpenRouter" }[m[1]] ?? m[1];
      return `${name} ${{ connected: "verbunden", disconnected: "getrennt", failed: "Verbindung fehlgeschlagen" }[m[2]]}`;
    }
    return ev;
  }

  async function setRetention(days: number) {
    try {
      settings = await put<Settings>("/api/settings", { retention_days: days });
      app.toast("Aufbewahrungsfrist gespeichert – gilt ab der nächsten Synchronisation", "success");
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Speichern fehlgeschlagen.", "error");
    }
  }

  async function doExport(password: string) {
    await download("/api/privacy/export", { password }, "forma-export.json");
    app.toast("Export heruntergeladen", "success");
    loadAudit();
  }

  async function eraseHealth(password: string) {
    await post("/api/privacy/erase-health", { password });
    app.toast("Alle Gesundheitsdaten wurden gelöscht", "success");
    app.dataVersion++;
    loadAudit();
  }

  async function eraseAll(password: string) {
    const res = await post<{ key_rotated: boolean }>("/api/privacy/erase-all", { password });
    setCsrf(null);
    if (res.key_rotated) location.replace("/");
    else keyNotice = true;
  }

  const visible = $derived(showAll ? events : events?.slice(0, 8));
</script>

<section class="card">
  <div class="card-head"><h2 class="title">Aufbewahrung</h2></div>
  <div class="frow">
    <div>
      <p class="small strong">Gesundheitsdaten automatisch löschen nach</p>
      <p class="tiny faint">Ältere Tageswerte, Aktivitäten, Messungen und Coach-Nachrichten werden bei jeder Synchronisation entfernt (Speicherbegrenzung, Art. 5 DSGVO). Selbst eingetragene Messungen, importierte Ernährungsdaten und Laborbefunde bleiben, bis du sie löschst.</p>
    </div>
    <select class="select narrow" aria-label="Aufbewahrungsfrist" value={settings.retention_days} onchange={(e) => setRetention(Number(e.currentTarget.value))}>
      {#each RETENTION as r (r.value)}<option value={r.value}>{r.label}</option>{/each}
    </select>
  </div>
</section>

<section class="card">
  <div class="card-head"><h2 class="title">Deine Rechte</h2></div>
  <div class="action">
    <span class="ico"><Icon name="download" size={18} /></span>
    <div class="grow">
      <p class="small strong">Daten exportieren</p>
      <p class="tiny faint">Alle gespeicherten Daten als JSON (Auskunft & Datenübertragbarkeit, Art. 15/20 DSGVO). Nicht enthalten sind Zugangsschlüssel und aufbewahrte Befund-PDFs; die lädst du unter Körper → Blutwerte herunter.</p>
    </div>
    <button class="btn btn-sm" onclick={() => (exportOpen = true)}>Exportieren</button>
  </div>
  <div class="action">
    <span class="ico warn"><Icon name="database" size={18} /></span>
    <div class="grow">
      <p class="small strong">Gesundheitsdaten löschen</p>
      <p class="tiny faint">Entfernt alle Messwerte, importierte Ernährungsdaten, Laborbefunde, Trainings, den Coach-Verlauf und gesundheitsbezogene Profilangaben. Konto, Verbindungen und Präferenzen bleiben erhalten.</p>
    </div>
    <button class="btn btn-sm btn-danger" onclick={() => (eraseHealthOpen = true)}>Löschen</button>
  </div>
  <div class="action">
    <span class="ico bad"><Icon name="trash" size={18} /></span>
    <div class="grow">
      <p class="small strong">Alles löschen</p>
      <p class="tiny faint">Setzt die Instanz unwiderruflich zurück: Konto, Profil, Schlüssel und sämtliche Daten (Art. 17 DSGVO).</p>
    </div>
    <button class="btn btn-sm btn-danger" onclick={() => (eraseAllOpen = true)}>Zurücksetzen</button>
  </div>
</section>

<section class="card">
  <div class="card-head"><h2 class="title">Protokoll</h2><span class="tiny faint">Sicherheitsrelevante Ereignisse, ohne Gesundheitsdaten</span></div>
  {#if !events}
    <div class="skeleton sk"></div>
  {:else if !events.length}
    <p class="muted small">Keine Einträge.</p>
  {:else}
    <ul class="log">
      {#each visible ?? [] as e, i (i)}
        <li>
          <span class="small">{label(e.event)}</span>
          {#if e.detail && !/^(settings|profile)\./.test(e.event)}<span class="tiny faint detail">{e.detail}</span>{/if}
          <time class="tiny faint num" datetime={new Date(e.ts * 1000).toISOString()}>{new Date(e.ts * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" })}</time>
        </li>
      {/each}
    </ul>
    {#if events.length > 8}
      <button class="btn btn-sm btn-ghost more" onclick={() => (showAll = !showAll)}>{showAll ? "Weniger anzeigen" : `Alle ${events.length} anzeigen`}</button>
    {/if}
  {/if}
</section>

<PasswordPrompt bind:open={exportOpen} title="Daten exportieren" action="Exportieren" onconfirm={doExport}>
  Die Exportdatei enthält deine Gesundheitsdaten im Klartext. Bewahre sie sicher auf.
</PasswordPrompt>

<PasswordPrompt bind:open={eraseHealthOpen} title="Gesundheitsdaten löschen?" action="Endgültig löschen" danger confirmWord="LÖSCHEN" onconfirm={eraseHealth}>
  Alle Messwerte (auch selbst eingetragene), importierte Ernährungsdaten, Laborbefunde samt PDFs, Trainings, Routinen, der Trainingsplan, der Coach-Verlauf sowie gesundheitsbezogene Profilangaben (Gewicht, Körperfett, VO2max, Herzfrequenzwerte, Zielgewicht, Einschränkungen) werden dauerhaft gelöscht. Konto, Verbindungen und Präferenzen bleiben. Bei der nächsten Synchronisation lädt Forma die Garmin-Daten der letzten Wochen (Erstabgleich-Zeitraum) und alle Hevy-Workouts erneut. Selbst Eingetragenes, importierte Ernährungsdaten und Laborbefunde lassen sich nicht wiederherstellen.
</PasswordPrompt>

<PasswordPrompt bind:open={eraseAllOpen} title="Instanz zurücksetzen?" action="Alles löschen" danger confirmWord="LÖSCHEN" onconfirm={eraseAll}>
  Sämtliche Daten, Zugangsschlüssel und dein Konto werden unwiderruflich gelöscht. Danach ist ein neuer Setup-Code aus dem Container-Log nötig. Lösche auch deine Backups und jede gesicherte Kopie des Master-Schlüssels – mit ihr bleiben alte Backups lesbar.
</PasswordPrompt>

<Modal bind:open={() => keyNotice, () => location.replace("/")} title="Daten gelöscht – Schlüssel noch ersetzen">
  <p class="muted small">Alle Daten sind gelöscht. Der Master-Schlüssel konnte aber nicht automatisch ersetzt werden (er stammt aus <code>FORMA_MASTER_KEY</code> oder einer schreibgeschützten Datei). Bitte tausche ihn selbst aus, sonst bleiben alte Backups lesbar.</p>
  {#snippet footer()}
    <button class="btn btn-primary" onclick={() => location.replace("/")}>Verstanden</button>
  {/snippet}
</Modal>

<style>
  section + section {
    margin-top: var(--s-4);
  }
  .frow {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 20px;
  }
  .narrow {
    width: 170px;
    flex: none;
  }
  .strong {
    font-weight: 600;
  }
  .action {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 14px 0;
    border-top: 1px solid var(--line);
  }
  .action:first-of-type {
    border-top: 0;
    padding-top: 0;
  }
  .ico {
    flex: none;
    width: 38px;
    height: 38px;
    border-radius: 10px;
    display: grid;
    place-items: center;
    background: var(--fill);
    color: var(--text-2);
  }
  .ico.warn {
    color: var(--fair-text);
  }
  .ico.bad {
    color: var(--poor-text);
  }
  .grow {
    flex: 1;
    min-width: 0;
  }
  .sk {
    height: 120px;
  }
  .log {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  .log li {
    display: flex;
    align-items: baseline;
    gap: 10px;
    padding: 9px 0;
    border-top: 1px solid var(--line);
  }
  .log li:first-child {
    border-top: 0;
  }
  .detail {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .log time {
    margin-left: auto;
    white-space: nowrap;
  }
  .more {
    margin-top: 6px;
  }
  @media (max-width: 640px) {
    .frow,
    .action {
      flex-wrap: wrap;
    }
    .action .grow {
      flex: 1 1 calc(100% - 60px);
    }
    .action .btn {
      width: 100%;
    }
    .narrow {
      width: 100%;
    }
  }
</style>
