<script lang="ts">
  import { tick } from "svelte";
  import { ApiError, del, get, stream } from "../lib/api";
  import { app } from "../lib/app.svelte";
  import { link } from "../lib/router.svelte";
  import Icon from "../lib/components/Icon.svelte";
  import Markdown from "../lib/components/Markdown.svelte";
  import Modal from "../lib/components/Modal.svelte";
  import Spinner from "../lib/components/Spinner.svelte";

  type Msg = { id: number | string; role: "user" | "assistant"; content: string; error?: boolean };
  type Status = { configured: boolean; consent: boolean; model: string | null };

  const MAX_LEN = 2000;
  const SUGGESTIONS = [
    "Wie sollte ich heute trainieren?",
    "Wie hat sich meine Erholung diese Woche entwickelt?",
    "Welche Muskelgruppen vernachlässige ich?",
    "Bin ich gerade übertrainiert?",
    "Wie kann ich meinen Schlaf verbessern?",
  ];

  let status = $state<Status | null>(null);
  let messages = $state<Msg[]>([]);
  let input = $state("");
  let busy = $state(false);
  let controller: AbortController | null = null;
  let scroller: HTMLDivElement | undefined = $state();
  let textarea: HTMLTextAreaElement | undefined = $state();
  let contextOpen = $state(false);
  let contextText = $state<string | null>(null);
  let clearOpen = $state(false);

  async function load() {
    try {
      status = await get<Status>("/api/coach/status");
      if (status.configured && status.consent) {
        const r = await get<{ messages: { id: number; role: "user" | "assistant"; content: string }[] }>("/api/coach/messages");
        messages = r.messages.reverse();
        await scrollDown();
      }
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Coach konnte nicht geladen werden.", "error");
    }
  }

  $effect(() => {
    load();
    return () => controller?.abort();
  });

  async function scrollDown() {
    await tick();
    scroller?.scrollTo({ top: scroller.scrollHeight, behavior: "smooth" });
  }

  async function send(text: string) {
    const message = text.trim().slice(0, MAX_LEN);
    if (!message || busy) return;
    input = "";
    resize();
    busy = true;
    messages.push({ id: `u${Date.now()}`, role: "user", content: message });
    messages.push({ id: `a${Date.now()}`, role: "assistant", content: "" });
    const answer = messages[messages.length - 1];
    await scrollDown();
    controller = new AbortController();
    try {
      await stream(
        "/api/coach/chat",
        { message },
        (ev) => {
          if (ev.delta) {
            answer.content += ev.delta;
            if (scroller && scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 120) scroller.scrollTop = scroller.scrollHeight;
          } else if (ev.error) {
            answer.content = ev.error;
            answer.error = true;
          }
        },
        controller.signal,
      );
      if (!answer.content) {
        answer.content = "Keine Antwort erhalten.";
        answer.error = true;
      }
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") {
        if (!answer.content) answer.content = "Abgebrochen.";
      } else {
        answer.content = e instanceof ApiError ? e.message : "Verbindung zum Coach fehlgeschlagen.";
        answer.error = true;
      }
    } finally {
      busy = false;
      controller = null;
      await scrollDown();
      textarea?.focus();
    }
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      send(input);
    }
  }

  function resize() {
    if (!textarea) return;
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, 180)}px`;
  }

  async function openContext() {
    contextOpen = true;
    contextText = null;
    try {
      contextText = (await get<{ context: string }>("/api/coach/context")).context;
    } catch (e) {
      contextText = e instanceof ApiError ? e.message : "Kontext konnte nicht geladen werden.";
    }
  }

  async function clearHistory() {
    try {
      await del("/api/coach/messages");
      messages = [];
      clearOpen = false;
      app.toast("Verlauf gelöscht", "success");
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Löschen fehlgeschlagen.", "error");
    }
  }

  const modelName = $derived(status?.model?.replace(/^mistralai\//, "") ?? "");
</script>

<div class="page coach">
  <header class="page-head">
    <div>
      <p class="eyebrow">KI-Coach</p>
      <h1 class="title-xl">Coach</h1>
    </div>
    {#if status?.configured && status.consent}
      <div class="row actions">
        <span class="pill" title="Modell"><Icon name="sparkle" size={12} /> {modelName}</span>
        <button class="btn btn-ghost btn-sm" onclick={openContext}><Icon name="eye" size={15} /> Geteilte Daten</button>
        {#if messages.length}
          <button class="icon-btn" title="Verlauf löschen" aria-label="Verlauf löschen" onclick={() => (clearOpen = true)}><Icon name="trash" size={16} /></button>
        {/if}
      </div>
    {/if}
  </header>

  {#if !status}
    <div class="skeleton sk"></div>
  {:else if !status.configured || !status.consent}
    <section class="card setup">
      <span class="setup-ico"><Icon name="coach" size={26} /></span>
      <h2 class="title">{status.configured ? "Einwilligung erforderlich" : "KI-Coach einrichten"}</h2>
      <p class="muted small">
        {#if status.configured}
          Damit der Coach antworten kann, werden ausgewählte, minimierte Gesundheitsdaten an Mistral AI (über OpenRouter) übermittelt. Dafür ist deine ausdrückliche Einwilligung nach Art. 9 DSGVO nötig.
        {:else}
          Hinterlege einen OpenRouter-API-Schlüssel und wähle ein Mistral-Modell. Deine Daten werden nur minimiert, ohne Namen oder Kennungen und mit Zero Data Retention übermittelt.
        {/if}
      </p>
      <a class="btn btn-primary" href="/settings" {@attach link}>Zu den Einstellungen</a>
    </section>
  {:else}
    <section class="card chat">
      <div class="scroll" bind:this={scroller}>
        {#if !messages.length}
          <div class="intro">
            <span class="setup-ico"><Icon name="coach" size={24} /></span>
            <h2 class="title">Frag deinen Coach</h2>
            <p class="muted small">Der Coach kennt deine Erholung, Belastung, Schlaf und die letzten Einheiten – aber weder deinen Namen noch dein Geburtsdatum.</p>
            <div class="chips suggestions">
              {#each SUGGESTIONS as s (s)}<button class="chip" onclick={() => send(s)}>{s}</button>{/each}
            </div>
          </div>
        {:else}
          {#each messages as m (m.id)}
            <div class={[`msg ${m.role}`, { error: m.error }]}>
              {#if m.role === "assistant"}
                <span class="avatar" aria-hidden="true"><Icon name="sparkle" size={14} /></span>
                <div class="bubble">
                  {#if m.content}<Markdown source={m.content} />{:else}<span class="typing" aria-label="Coach schreibt"><i></i><i></i><i></i></span>{/if}
                </div>
              {:else}
                <div class="bubble">{m.content}</div>
              {/if}
            </div>
          {/each}
        {/if}
      </div>

      <form
        class="composer"
        onsubmit={(e) => {
          e.preventDefault();
          send(input);
        }}
      >
        <textarea
          bind:this={textarea}
          bind:value={input}
          oninput={resize}
          onkeydown={onKey}
          rows="1"
          maxlength={MAX_LEN}
          placeholder="Nachricht an den Coach …"
          aria-label="Nachricht"
          disabled={busy}
        ></textarea>
        {#if busy}
          <button type="button" class="send stop" title="Stoppen" aria-label="Antwort stoppen" onclick={() => controller?.abort()}><span class="stop-sq"></span></button>
        {:else}
          <button type="submit" class="send" title="Senden" aria-label="Senden" disabled={!input.trim()}><Icon name="arrowUp" size={18} stroke={2.2} /></button>
        {/if}
      </form>
      <p class="tiny faint disclaimer">Keine medizinische Beratung. Bei Beschwerden wende dich an eine Ärztin oder einen Arzt.</p>
    </section>
  {/if}
</div>

<Modal bind:open={contextOpen} title="An die KI übermittelte Daten" wide>
  <p class="muted small">Genau dieser Datenblock wird zusammen mit deiner Frage an das Modell gesendet, dazu die letzten 20 Nachrichten dieses Chats. Keine Namen, kein Geburtsdatum, keine Geräte- oder Konto-Kennungen, keine GPS-Daten.</p>
  {#if contextText === null}
    <div class="center"><Spinner size={22} /></div>
  {:else}
    <pre class="context">{contextText}</pre>
  {/if}
</Modal>

<Modal bind:open={clearOpen} title="Verlauf löschen?">
  <p class="muted small">Alle gespeicherten Coach-Nachrichten werden unwiderruflich gelöscht.</p>
  {#snippet footer()}
    <button class="btn" onclick={() => (clearOpen = false)}>Abbrechen</button>
    <button class="btn btn-danger" onclick={clearHistory}>Löschen</button>
  {/snippet}
</Modal>

<style>
  .coach {
    display: flex;
    flex-direction: column;
    height: 100dvh;
    padding-bottom: var(--s-5, 24px);
  }
  .actions {
    gap: 8px;
  }
  .sk {
    flex: 1;
  }
  .setup {
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    gap: 14px;
    padding: 56px 32px;
    max-width: 620px;
    margin: 40px auto 0;
  }
  .setup-ico {
    width: 52px;
    height: 52px;
    border-radius: 16px;
    display: grid;
    place-items: center;
    background: linear-gradient(135deg, color-mix(in srgb, var(--c-sleep) 35%, transparent), color-mix(in srgb, var(--c-hrv) 30%, transparent));
  }
  .chat {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    padding: 0;
    overflow: hidden;
  }
  .scroll {
    flex: 1;
    overflow-y: auto;
    padding: 28px 28px 12px;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }
  .intro {
    margin: auto;
    max-width: 560px;
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    gap: 12px;
  }
  .suggestions {
    justify-content: center;
    margin-top: 10px;
  }
  .msg {
    display: flex;
    gap: 12px;
    max-width: 760px;
    width: 100%;
  }
  .msg.user {
    align-self: flex-end;
    justify-content: flex-end;
  }
  .msg.user .bubble {
    background: var(--inverse);
    color: var(--on-inverse);
    padding: 10px 15px;
    border-radius: 18px 18px 4px 18px;
    max-width: 80%;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  .msg.assistant .bubble {
    flex: 1;
    min-width: 0;
    padding-top: 3px;
    line-height: 1.55;
  }
  .msg.error .bubble {
    color: var(--c-poor);
  }
  .avatar {
    flex: none;
    width: 28px;
    height: 28px;
    border-radius: 9px;
    display: grid;
    place-items: center;
    background: var(--fill-2);
  }
  .typing {
    display: inline-flex;
    gap: 4px;
    padding: 8px 0;
  }
  .typing i {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--text-3);
    animation: blink 1.2s infinite both;
  }
  .typing i:nth-child(2) {
    animation-delay: 0.2s;
  }
  .typing i:nth-child(3) {
    animation-delay: 0.4s;
  }
  @keyframes blink {
    0%,
    80%,
    100% {
      opacity: 0.25;
    }
    40% {
      opacity: 1;
    }
  }
  .composer {
    display: flex;
    align-items: flex-end;
    gap: 10px;
    margin: 0 20px;
    padding: 8px 8px 8px 16px;
    border-radius: 22px;
    border: 1px solid var(--line);
    background: var(--fill);
    transition: border-color 0.15s;
  }
  .composer:focus-within {
    border-color: var(--line-strong, var(--text-3));
  }
  textarea {
    flex: 1;
    resize: none;
    border: 0;
    outline: 0;
    background: transparent;
    color: var(--text);
    font: inherit;
    font-size: 15px;
    line-height: 1.45;
    padding: 6px 0;
    max-height: 180px;
  }
  .send {
    flex: none;
    width: 34px;
    height: 34px;
    border-radius: 50%;
    border: 0;
    display: grid;
    place-items: center;
    background: var(--inverse);
    color: var(--on-inverse);
    cursor: pointer;
    transition: opacity 0.15s;
  }
  .send:disabled {
    opacity: 0.3;
    cursor: default;
  }
  .stop-sq {
    width: 11px;
    height: 11px;
    border-radius: 2px;
    background: var(--on-inverse);
  }
  .disclaimer {
    text-align: center;
    padding: 8px 20px 14px;
  }
  .context {
    margin-top: 14px;
    padding: 16px;
    border-radius: var(--r-md);
    background: var(--fill);
    font-size: 12.5px;
    line-height: 1.55;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    max-height: 60vh;
    overflow: auto;
  }
  .center {
    display: grid;
    place-items: center;
    padding: 32px;
  }
  @media (max-width: 860px) {
    .coach {
      height: calc(100dvh - 84px);
      padding-bottom: 12px;
    }
    .scroll {
      padding: 20px 16px 10px;
    }
    .composer {
      margin: 0 10px;
    }
    .actions .pill {
      display: none;
    }
  }
</style>
