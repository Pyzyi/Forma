<script lang="ts">
  import ErrorCard from "../lib/components/ErrorCard.svelte";
  import { router } from "../lib/router.svelte";
  import { ApiError, get, put } from "../lib/api";
  import { app } from "../lib/app.svelte";
  import type { Settings } from "../lib/types";
  import Icon from "../lib/components/Icon.svelte";
  import Segmented from "../lib/components/Segmented.svelte";
  import AiSection from "../lib/components/settings/AiSection.svelte";
  import ConnectionsSection from "../lib/components/settings/ConnectionsSection.svelte";
  import PrivacySection from "../lib/components/settings/PrivacySection.svelte";
  import ProfileSection from "../lib/components/settings/ProfileSection.svelte";
  import SecuritySection from "../lib/components/settings/SecuritySection.svelte";

  type Tab = "profile" | "connections" | "ai" | "security" | "privacy" | "appearance";
  const TABS: { id: Tab; label: string; icon: string }[] = [
    { id: "profile", label: "Profil", icon: "user" },
    { id: "connections", label: "Verbindungen", icon: "link" },
    { id: "ai", label: "KI-Coach", icon: "coach" },
    { id: "security", label: "Sicherheit", icon: "lock" },
    { id: "privacy", label: "Datenschutz", icon: "shield" },
    { id: "appearance", label: "Darstellung", icon: "palette" },
  ];

  const tab = $derived<Tab>(TABS.find((t) => t.id === router.query.get("tab"))?.id ?? "profile");
  let error = $state<string | null>(null);
  let tabs = $state<HTMLElement | null>(null);
  // On a phone the row scrolls: keep the chosen one in view.
  $effect(() => {
    void tab;
    const on = tabs?.querySelector<HTMLElement>("[aria-current=page]");
    if (tabs && on && tabs.scrollWidth > tabs.clientWidth) tabs.scrollLeft = on.offsetLeft - tabs.offsetLeft - (tabs.clientWidth - on.offsetWidth) / 2;
  });
  let settings = $state<Settings | null>(null);

  function load() {
    error = null;
    get<Settings>("/api/settings").then(
      (s) => (settings = s),
      (e) => (error = e instanceof ApiError ? e.message : "Die Einstellungen konnten nicht geladen werden."),
    );
  }
  $effect(load);

  function select(id: Tab) {
    router.go(id === "profile" ? "/settings" : `/settings?tab=${id}`, true);
  }

  let theme = $state(app.theme);
  $effect(() => {
    if (settings) theme = settings.theme;
  });

  async function setTheme(value: Settings["theme"]) {
    app.applyTheme(value);
    await save({ theme: value });
  }

  async function save(patch: Partial<Settings>) {
    try {
      settings = await put<Settings>("/api/settings", patch);
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Speichern fehlgeschlagen.", "error");
    }
  }
</script>

{#snippet signout()}
  <button class="btn btn-block signout" type="button" onclick={() => app.logout()}><Icon name="logout" size={17} /> Abmelden</button>
{/snippet}

<div class="page">
  <header class="page-head">
    <div>
      <p class="eyebrow">Forma</p>
      <h1 class="title-xl">Einstellungen</h1>
    </div>
  </header>

  <div class="layout">
    <nav bind:this={tabs} class="tabs" aria-label="Bereiche">
      {#each TABS as t (t.id)}
        <button class={["tab", { active: tab === t.id }]} aria-current={tab === t.id ? "page" : undefined} onclick={() => select(t.id)}>
          <Icon name={t.icon} size={17} />
          <span>{t.label}</span>
        </button>
      {/each}
    </nav>

    <div class="content">
      {#if tab === "profile"}
        <ProfileSection />
      {:else if tab === "connections"}
        <ConnectionsSection />
        {#if settings}
          <section class="card auto">
            <div class="card-head"><h2 class="title">Automatische Synchronisation</h2></div>
            <div class="frow">
              <p class="tiny faint">Holt den heutigen Tag, solange die App offen ist. Im Hintergrund höchstens alle 15 Minuten. Neue Werte gibt es erst, wenn deine Uhr sie an Garmin Connect übertragen hat.</p>
              <Segmented
                label="Abstand"
                bind:value={() => settings?.sync_minutes ?? 5, (v) => save({ sync_minutes: v })}
                options={[
                  { value: 5, label: "5 min" },
                  { value: 15, label: "15 min" },
                  { value: 30, label: "30 min" },
                  { value: 60, label: "1 h" },
                ]}
              />
            </div>
          </section>
        {/if}
      {:else if !settings}
        {#if error}<ErrorCard message={error} onretry={load} />{:else}<div class="skeleton sk"></div>{/if}
        {#if tab === "security"}{@render signout()}{/if}
      {:else if tab === "ai"}
        <AiSection bind:settings />
      {:else if tab === "security"}
        <SecuritySection />
        {@render signout()}
      {:else if tab === "privacy"}
        <PrivacySection bind:settings />
      {:else if tab === "appearance"}
        <section class="card">
          <div class="card-head"><h2 class="title">Darstellung</h2></div>
          <div class="frow">
            <span class="small">Erscheinungsbild</span>
            <Segmented
              label="Erscheinungsbild"
              bind:value={() => theme, (v) => {
                theme = v;
                setTheme(v);
              }}
              options={[
                { value: "dark", label: "Dunkel" },
                { value: "light", label: "Hell" },
                { value: "system", label: "System" },
              ]}
            />
          </div>
        </section>
        <section class="card about">
          <div class="card-head"><h2 class="title">Über Forma</h2></div>
          <dl>
            <dt>Version</dt>
            <dd class="num">{settings.version}</dd>
            <dt>Modus</dt>
            <dd>{settings.demo ? "Demo (simulierte Daten)" : "Produktiv"}</dd>
            <dt>Speicherung</dt>
            <dd>Lokal auf deinem Server, AES-256-GCM verschlüsselt</dd>
          </dl>
        </section>
      {/if}
    </div>
  </div>
</div>

<style>
  .auto :global(.seg button) {
    height: 38px;
  }
  .auto,
  .signout {
    margin-top: var(--s-4);
  }
  .signout {
    height: 46px;
  }
  .layout {
    display: grid;
    grid-template-columns: 210px minmax(0, 1fr);
    gap: 28px;
    align-items: start;
  }
  .tabs {
    position: sticky;
    top: 28px;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .tab {
    display: flex;
    align-items: center;
    gap: 11px;
    height: 40px;
    padding: 0 12px;
    border: 0;
    border-radius: 10px;
    background: transparent;
    color: var(--text-2);
    font: inherit;
    font-size: 14px;
    font-weight: 550;
    text-align: left;
    cursor: pointer;
    transition: background 0.15s var(--ease), color 0.15s;
  }
  .tab:hover {
    background: var(--fill);
    color: var(--text);
  }
  .tab.active {
    background: var(--fill-2);
    color: var(--text);
  }
  .content {
    min-width: 0;
    max-width: 820px;
  }
  .sk {
    height: 300px;
  }
  .frow {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
  }
  .about {
    margin-top: var(--s-4);
  }
  dl {
    display: grid;
    grid-template-columns: 140px 1fr;
    gap: 10px 16px;
    margin: 0;
    font-size: 14px;
  }
  dt {
    color: var(--text-3);
  }
  dd {
    margin: 0;
  }
  @media (max-width: 860px) {
    .layout {
      grid-template-columns: 1fr;
      gap: 16px;
    }
    .tabs {
      position: static;
      flex-direction: row;
      overflow-x: auto;
      scrollbar-width: none;
      margin: 0 -16px;
      padding: 0 16px;
    }
    .tab {
      flex: none;
      height: 36px;
      border-radius: 999px;
    }
  }
</style>
