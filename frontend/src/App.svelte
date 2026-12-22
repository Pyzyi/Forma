<script lang="ts">
  import { onMount } from "svelte";
  import { get } from "./lib/api";
  import { app } from "./lib/app.svelte";
  import { link, router } from "./lib/router.svelte";
  import { relative } from "./lib/format";
  import type { Settings } from "./lib/types";
  import Icon from "./lib/components/Icon.svelte";
  import Logo from "./lib/components/Logo.svelte";
  import Spinner from "./lib/components/Spinner.svelte";
  import Toasts from "./lib/components/Toasts.svelte";
  import Login from "./routes/Login.svelte";
  import Onboarding from "./routes/Onboarding.svelte";
  import Today from "./routes/Today.svelte";
  import Day from "./routes/Day.svelte";
  import Metric from "./routes/Metric.svelte";
  import Trends from "./routes/Trends.svelte";
  import Training from "./routes/Training.svelte";
  import Body from "./routes/Body.svelte";
  import Coach from "./routes/Coach.svelte";
  import SettingsPage from "./routes/Settings.svelte";

  const NAV = [
    { href: "/", label: "Heute", icon: "today" },
    { href: "/trends", label: "Trends", icon: "trends" },
    { href: "/training", label: "Training", icon: "training" },
    { href: "/body", label: "Körper", icon: "body" },
    { href: "/coach", label: "Coach", icon: "coach" },
    { href: "/settings", label: "Einstellungen", icon: "settings" },
  ] as const;

  const METRIC_TITLE: Record<string, string> = {
    heart: "Herzfrequenz",
    battery: "Body Battery",
    sleep: "Schlaf",
    hrv: "HRV",
    steps: "Schritte",
    recovery: "Erholung",
  };

  let bootError = $state<string | null>(null);

  // Every minute, and when the app comes back to the front: ask for fresh data.
  // The server only syncs if the chosen interval has passed.
  $effect(() => {
    const tick = () => {
      app.clock = Date.now();
      void app.refreshLive();
    };
    const onVisible = () => {
      if (!document.hidden) tick();
    };
    const timer = setInterval(tick, 60_000);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  });
  const section = $derived(router.path === "/day" || router.path === "/metric" ? "/" : router.path);
  const ready = $derived(app.auth?.authenticated && app.auth?.onboarding_complete);

  async function bootstrapSession() {
    try {
      const s = await get<Settings>("/api/settings");
      app.applyTheme(s.theme);
    } catch {
      /* default theme */
    }
    await app.pollSync();
    void app.refreshLive();
  }

  async function boot() {
    try {
      await app.loadAuth();
      bootError = null;
      if (ready) await bootstrapSession();
    } catch {
      bootError = "Der Server ist nicht erreichbar.";
    }
  }
  onMount(() => {
    void boot();
    const online = () => (bootError ? void boot() : void app.dataVersion++);
    addEventListener("online", online);
    return () => removeEventListener("online", online);
  });

  async function onAuthenticated() {
    await app.loadAuth();
    if (ready) await bootstrapSession();
  }
</script>

<svelte:head><title>{section === "/" && router.path !== "/" ? (router.path === "/day" ? "Mein Tag" : (METRIC_TITLE[router.query.get("m") ?? ""] ?? "Details")) : NAV.find((i) => i.href === section)?.label} · Forma</title></svelte:head>

<Toasts />

{#if bootError}
  <div class="splash"><Logo size={40} /><p class="muted">{bootError}</p><button class="btn" type="button" onclick={boot}>Erneut versuchen</button></div>
{:else if !app.auth}
  <div class="splash"><Logo size={40} /><Spinner size={20} /></div>
{:else if !app.auth.has_user || (app.auth.authenticated && !app.auth.onboarding_complete)}
  <Onboarding onfinish={onAuthenticated} />
{:else if !app.auth.authenticated}
  <Login onlogin={onAuthenticated} />
{:else}
  <div class="shell">
    <aside class="sidebar">
      <a href="/" {@attach link} class="brand"><Logo /></a>
      <nav aria-label="Hauptnavigation">
        {#each NAV as item (item.href)}
          <a href={item.href} {@attach link} class={["nav-item", { active: section === item.href }]} aria-current={section === item.href ? "page" : undefined}>
            <Icon name={item.icon} size={19} />
            <span>{item.label}</span>
          </a>
        {/each}
      </nav>
      <div class="side-foot">
        <button class="sync" type="button" onclick={() => app.startSync()} disabled={app.sync?.running}>
          {#if app.sync?.running}
            <Spinner size={14} />
            <span class="grow">{app.sync.message || "Synchronisiere…"}</span>
          {:else}
            <Icon name="refresh" size={15} />
            <span class="grow">Sync {relative(app.sync?.finished_at, app.clock)}</span>
          {/if}
        </button>
        {#if app.auth.demo}<span class="pill demo">Demo-Modus</span>{/if}
        <button class="nav-item logout" type="button" onclick={() => app.logout()}><Icon name="logout" size={19} /><span>Abmelden</span></button>
      </div>
    </aside>

    <main class="main">
      {#key router.path}
        <div class="fade-up">
          {#if router.path === "/"}<Today />
          {:else if router.path === "/day"}<Day />
          {:else if router.path === "/metric"}<Metric />
          {:else if router.path === "/trends"}<Trends />
          {:else if router.path === "/training"}<Training />
          {:else if router.path === "/body"}<Body />
          {:else if router.path === "/coach"}<Coach />
          {:else if router.path === "/settings"}<SettingsPage />
          {/if}
        </div>
      {/key}
    </main>

    <nav class="tabbar" aria-label="Navigation">
      {#each NAV as item (item.href)}
        <a href={item.href} {@attach link} class={["tab", { active: section === item.href }]} aria-current={section === item.href ? "page" : undefined}>
          <Icon name={item.icon} size={22} />
          <span>{item.href === "/settings" ? "Mehr" : item.label}</span>
        </a>
      {/each}
    </nav>
  </div>
{/if}

<style>
  .splash {
    min-height: 100dvh;
    display: grid;
    place-content: center;
    justify-items: center;
    gap: 20px;
  }
  .shell {
    display: grid;
    grid-template-columns: var(--sidebar) minmax(0, 1fr);
    min-height: 100dvh;
  }
  .sidebar {
    position: sticky;
    top: 0;
    height: 100dvh;
    display: flex;
    flex-direction: column;
    gap: 28px;
    padding: 24px 14px 18px;
    border-right: 1px solid var(--line);
    background: var(--bg);
  }
  .brand {
    padding: 2px 10px;
  }
  nav {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .nav-item {
    display: flex;
    align-items: center;
    gap: 12px;
    height: 40px;
    padding: 0 12px;
    border-radius: 10px;
    color: var(--text-2);
    font-size: 14.5px;
    font-weight: 550;
    border: 0;
    background: transparent;
    cursor: pointer;
    transition: background 0.15s, color 0.15s;
    width: 100%;
    text-align: left;
  }
  .nav-item:hover {
    background: var(--fill);
    color: var(--text);
  }
  .nav-item.active {
    background: var(--fill-2);
    color: var(--text);
  }
  .side-foot {
    margin-top: auto;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .sync {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 12px;
    border-radius: 12px;
    border: 1px solid var(--line);
    background: var(--card);
    color: var(--text-2);
    font-size: 12.5px;
    cursor: pointer;
    text-align: left;
  }
  .sync:hover:not(:disabled) {
    color: var(--text);
  }
  .sync:disabled {
    cursor: progress;
  }
  .demo {
    align-self: flex-start;
    margin-left: 12px;
    color: var(--fair-text);
    background: color-mix(in srgb, var(--c-fair) 14%, transparent);
  }
  .logout {
    font-size: 13.5px;
  }
  .main {
    min-width: 0;
  }
  .tabbar {
    display: none;
  }

  @media (max-width: 860px) {
    .shell {
      grid-template-columns: 1fr;
    }
    .sidebar {
      display: none;
    }
    .tabbar {
      display: grid;
      grid-template-columns: repeat(6, minmax(0, 1fr));
      position: fixed;
      left: 0;
      right: 0;
      bottom: 0;
      padding: 8px 6px calc(8px + env(safe-area-inset-bottom));
      background: color-mix(in srgb, var(--bg) 82%, transparent);
      backdrop-filter: blur(20px) saturate(1.4);
      border-top: 1px solid var(--line);
      z-index: 50;
    }
    .tab {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 3px;
      font-size: 10.5px;
      font-weight: 550;
      color: var(--text-3);
      padding: 4px 0;
    }
    .tab.active {
      color: var(--text);
    }
  }
</style>
