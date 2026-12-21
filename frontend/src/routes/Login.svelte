<script lang="ts">
  import { post, ApiError } from "../lib/api";
  import { app } from "../lib/app.svelte";
  import Logo from "../lib/components/Logo.svelte";
  import Spinner from "../lib/components/Spinner.svelte";
  import Icon from "../lib/components/Icon.svelte";
  import InsecureNotice from "../lib/components/InsecureNotice.svelte";

  let { onlogin }: { onlogin: () => void } = $props();
  let password = $state("");
  let busy = $state(false);
  let error = $state<string | null>(null);

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    busy = true;
    error = null;
    try {
      const res = await post<{ csrf_token: string }>("/api/auth/login", { password });
      app.setSession(res.csrf_token);
      password = "";
      onlogin();
    } catch (err) {
      error = err instanceof ApiError ? err.message : "Anmeldung fehlgeschlagen.";
    } finally {
      busy = false;
    }
  }
</script>

<div class="wrap">
  <form class="panel fade-up" onsubmit={submit}>
    <Logo size={44} wordmark={false} />
    <div class="stack head">
      <h1 class="title-xl">Willkommen zurück</h1>
      <p class="muted">Deine Daten bleiben auf deinem Server – verschlüsselt.</p>
    </div>
    <InsecureNotice />
    <div class="field">
      <label for="pw">Passwort</label>
      <!-- svelte-ignore a11y_autofocus -->
      <input id="pw" class="input" type="password" autocomplete="current-password" bind:value={password} required maxlength="256" autofocus />
    </div>
    {#if error}<p class="error-text" role="alert">{error}</p>{/if}
    <button class="btn btn-primary btn-lg btn-block" disabled={busy || !password}>
      {#if busy}<Spinner />{/if} Anmelden
    </button>
    <p class="foot tiny faint"><Icon name="lock" size={13} /> Lokal gehostet · AES-256-GCM · Argon2id</p>
  </form>
</div>

<style>
  .wrap {
    min-height: 100dvh;
    display: grid;
    place-items: center;
    padding: 24px;
  }
  .panel {
    width: min(400px, 100%);
    display: flex;
    flex-direction: column;
    gap: 22px;
  }
  .head {
    gap: 8px;
  }
  .foot {
    display: flex;
    align-items: center;
    gap: 6px;
    justify-content: center;
  }
</style>
