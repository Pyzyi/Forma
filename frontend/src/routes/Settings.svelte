<script lang="ts">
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

  const initial = new URLSearchParams(location.search).get("tab");
  let tab = $state<Tab>(TABS.some((t) => t.id === initial) ? (initial as Tab) : "profile");
  let settings = $state<Settings | null>(null);

  $effect(() => {
    get<Settings>("/api/settings").then(
      (s) => (settings = s),
      (e) => app.toast(e instanceof ApiError ? e.message : "Einstellungen konnten nicht geladen werden.", "error"),
    );
  });

  function select(id: Tab) {
    tab = id;
    history.replaceState(history.state, "", id === "profile" ? "/settings" : `/settings?tab=${id}`);
  }

  let theme = $state(app.theme);
  $effect(() => {
    if (settings) theme = settings.theme;
  });

  async function setTheme(value: Settings["theme"]) {
    app.applyTheme(value);
    try {
      settings = await put<Settings>("/api/settings", { theme: value });
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Speichern fehlgeschlagen.", "error");
    }
  }
</script>

<div class="page">
  <header class="page-head">
    <div>
      <p class="eyebrow">Forma</p>
      <h1 class="title-xl">Einstellungen</h1>
    </div>
  </header>

  <div class="layout">
    <nav class="tabs" aria-label="Bereiche">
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
      {:else if !settings}
        <div class="skeleton sk"></div>
      {:else if tab === "ai"}
        <AiSection bind:settings />
      {:else if tab === "security"}
        <SecuritySection />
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
