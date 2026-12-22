<script lang="ts">
  import { ApiError, del, get, post } from "../../api";
  import { app } from "../../app.svelte";
  import { relative } from "../../format";
  import Icon from "../Icon.svelte";
  import Spinner from "../Spinner.svelte";

  type Sess = { id: string; created_at: number; last_seen: number; client: string | null; current: boolean };

  let current = $state("");
  let next = $state("");
  let repeat = $state("");
  let busy = $state(false);
  let sessions = $state<Sess[] | null>(null);

  const loadSessions = () =>
    get<{ sessions: Sess[] }>("/api/auth/sessions").then(
      (r) => (sessions = r.sessions),
      () => (sessions = []),
    );
  $effect(() => {
    loadSessions();
  });

  const mismatch = $derived(repeat.length > 0 && next !== repeat);
  const tooShort = $derived(next.length > 0 && next.length < 12);

  async function change(e: SubmitEvent) {
    e.preventDefault();
    if (mismatch || tooShort) return;
    busy = true;
    try {
      await post("/api/auth/password", { current_password: current, new_password: next });
      current = next = repeat = "";
      app.toast("Passwort geändert – andere Sitzungen wurden abgemeldet", "success");
      await loadSessions();
    } catch (err) {
      app.toast(err instanceof ApiError ? err.message : "Ändern fehlgeschlagen.", "error");
    } finally {
      busy = false;
    }
  }

  async function revokeOthers() {
    try {
      await post("/api/auth/sessions/revoke-others");
      app.toast("Andere Sitzungen abgemeldet", "success");
      await loadSessions();
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Fehlgeschlagen.", "error");
    }
  }

  async function revoke(id: string) {
    try {
      await del(`/api/auth/sessions/${encodeURIComponent(id)}`);
      app.toast("Sitzung abgemeldet", "success");
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Fehlgeschlagen.", "error");
    }
    await loadSessions();
  }

  // The server stores a short hint such as "Firefox · Linux".
  const device = (hint: string | null) => (hint ? hint.replace(" · ", " auf ") : "Unbekanntes Gerät");
</script>

<section class="card">
  <div class="card-head"><h2 class="title">Passwort ändern</h2></div>
  <form class="stack" onsubmit={change}>
    <input class="sr-only" type="text" autocomplete="username" value="forma" readonly tabindex="-1" aria-hidden="true" />
    <div class="field">
      <label for="pw-cur">Aktuelles Passwort</label>
      <input id="pw-cur" class="input" type="password" autocomplete="current-password" maxlength="256" bind:value={current} />
    </div>
    <div class="grid two">
      <div class="field">
        <label for="pw-new">Neues Passwort</label>
        <input id="pw-new" class="input" type="password" autocomplete="new-password" maxlength="256" bind:value={next} />
        {#if tooShort}<p class="error-text">Mindestens 12 Zeichen.</p>{/if}
      </div>
      <div class="field">
        <label for="pw-rep">Wiederholen</label>
        <input id="pw-rep" class="input" type="password" autocomplete="new-password" maxlength="256" bind:value={repeat} />
        {#if mismatch}<p class="error-text">Passwörter stimmen nicht überein.</p>{/if}
      </div>
    </div>
    <div class="row end">
      <button class="btn btn-primary" disabled={busy || !current || !next || mismatch || tooShort || next !== repeat}>{#if busy}<Spinner />{/if} Passwort ändern</button>
    </div>
  </form>
</section>

<section class="card">
  <div class="card-head">
    <h2 class="title">Aktive Sitzungen</h2>
    {#if sessions && sessions.length > 1}<button class="btn btn-sm" onclick={revokeOthers}>Andere abmelden</button>{/if}
  </div>
  {#if !sessions}
    <div class="skeleton sk"></div>
  {:else}
    {#each sessions as s (s.id)}
      <div class="sess">
        <span class="ico"><Icon name="lock" size={16} /></span>
        <div class="grow">
          <p class="small strong">{device(s.client)} {#if s.current}<span class="pill cur">Dieses Gerät</span>{/if}</p>
          <p class="tiny faint">Angemeldet {relative(s.created_at)} · zuletzt aktiv {relative(s.last_seen)}</p>
        </div>
        {#if !s.current}<button class="btn btn-sm" onclick={() => revoke(s.id)} aria-label={`${device(s.client)} abmelden`}>Abmelden</button>{/if}
      </div>
    {/each}
  {/if}
  <p class="tiny faint foot">Sitzungen laufen nach Inaktivität automatisch ab. Cookies sind HttpOnly und SameSite=Strict.</p>
</section>

<style>
  section + section {
    margin-top: var(--s-4);
  }
  .two {
    grid-template-columns: 1fr 1fr;
  }
  .end {
    justify-content: flex-end;
  }
  .sk {
    height: 60px;
  }
  .sess {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 12px 0;
    border-top: 1px solid var(--line);
  }
  .ico {
    width: 36px;
    height: 36px;
    border-radius: 10px;
    display: grid;
    place-items: center;
    background: var(--fill);
    color: var(--text-2);
  }
  .grow {
    flex: 1;
    min-width: 0;
  }
  .strong {
    font-weight: 600;
  }
  .cur {
    margin-left: 6px;
    color: var(--good-text);
  }
  .foot {
    padding-top: 12px;
    border-top: 1px solid var(--line);
  }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }
  @media (max-width: 640px) {
    .two {
      grid-template-columns: 1fr;
    }
  }
</style>
