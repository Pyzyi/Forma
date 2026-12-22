<script lang="ts">
  import { tick, untrack } from "svelte";
  import { ApiError, get, post } from "../../api";
  import { app } from "../../app.svelte";
  import { recipients } from "../../consent";
  import { MAX_PAGES, type Box, type Page, cut, openAll, turn } from "../../scan";
  import type { LabRead, Settings } from "../../types";
  import Icon from "../Icon.svelte";
  import Spinner from "../Spinner.svelte";

  let { pages: given, truncated = false, oncancel, onread }: { pages: Page[]; truncated?: boolean; oncancel: () => void; onread: (read: LabRead, cuts: string[]) => void } = $props();

  // svelte-ignore state_referenced_locally
  let pages = $state.raw(given);
  let sure = $state(false);
  let busy = $state(false);
  let picker = $state<HTMLInputElement | null>(null);
  let list = $state<HTMLElement | null>(null);
  let coach = $state.raw<{ ready: boolean; to: string } | null>(null);

  Promise.all([get<{ configured: boolean; consent: boolean }>("/api/coach/status"), get<Settings>("/api/settings")])
    .then(([c, s]) => (coach = { ready: c.configured && c.consent, to: recipients(s.ai_only_mistral, s.ai_zdr) }))
    .catch(() => (coach = { ready: false, to: "" }));

  // Pictures are large: free them as soon as this view is gone.
  let gone = false;
  const abort = new AbortController();
  $effect(() => () => {
    gone = true;
    abort.abort();
    untrack(() => pages).forEach((p) => p.picture.close());
  });

  const draw = (picture: ImageBitmap) => (canvas: HTMLCanvasElement) => {
    const scale = Math.min(1, 1500 / Math.max(picture.width, picture.height));
    canvas.width = picture.width * scale;
    canvas.height = picture.height * scale;
    canvas.getContext("2d")!.drawImage(picture, 0, 0, canvas.width, canvas.height);
  };

  const MIN = 0.06;
  const within = (v: number, low: number, high: number) => Math.min(high, Math.max(low, v));
  type Part = "move" | "nw" | "ne" | "sw" | "se";
  function moved(b: Box, part: Part, dx: number, dy: number): Box {
    if (part === "move") return { ...b, x: within(b.x + dx, 0, 1 - b.w), y: within(b.y + dy, 0, 1 - b.h) };
    let [left, top, right, bottom] = [b.x, b.y, b.x + b.w, b.y + b.h];
    if (part.endsWith("w")) left = within(left + dx, 0, right - MIN);
    else right = within(right + dx, left + MIN, 1);
    if (part.startsWith("n")) top = within(top + dy, 0, bottom - MIN);
    else bottom = within(bottom + dy, top + MIN, 1);
    return { x: left, y: top, w: right - left, h: bottom - top };
  }
  function set(id: number, box: Box) {
    pages = pages.map((p) => (p.id === id ? { ...p, box } : p));
    sure = false; // the confirmation is about the frame as it was
  }

  let drag: { pointer: number; id: number; part: Part; x: number; y: number; box: Box; w: number; h: number } | null = null;
  function grab(e: PointerEvent, p: Page, part: Part) {
    if (busy || drag) return; // one finger at a time
    if (part === "move" && e.pointerType === "touch") return; // a finger scrolls the page, the corners do the rest
    e.preventDefault();
    e.stopPropagation();
    const node = e.currentTarget as HTMLElement;
    node.setPointerCapture(e.pointerId);
    const area = node.closest(".sheet")!.getBoundingClientRect();
    drag = { pointer: e.pointerId, id: p.id, part, x: e.clientX, y: e.clientY, box: p.box, w: area.width, h: area.height };
  }
  function pull(e: PointerEvent) {
    if (!busy && drag?.pointer === e.pointerId) set(drag.id, moved(drag.box, drag.part, (e.clientX - drag.x) / drag.w, (e.clientY - drag.y) / drag.h));
  }
  function release(e: PointerEvent) {
    if (drag?.pointer === e.pointerId) drag = null;
  }
  function nudge(e: KeyboardEvent, p: Page, part: Part) {
    if (busy) return;
    const step = e.shiftKey ? 0.05 : 0.01;
    const by = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
    if (!by) return;
    e.preventDefault();
    set(p.id, moved(p.box, part, by[0], by[1]));
  }

  async function rotate(p: Page) {
    busy = true;
    sure = false;
    try {
      const next = await turn(p);
      if (gone) return next.picture.close();
      pages = pages.map((x) => (x.id === p.id ? next : x));
    } catch {
      app.toast("Das Bild lässt sich nicht drehen.", "error");
    } finally {
      busy = false;
    }
  }
  async function drop(p: Page) {
    const at = pages.indexOf(p);
    pages = pages.filter((x) => x.id !== p.id);
    p.picture.close();
    sure = false;
    if (!pages.length) return oncancel();
    await tick();
    list?.querySelectorAll<HTMLElement>(".leave")[Math.min(at, pages.length - 1)]?.focus();
  }
  async function add(files: FileList | null) {
    const all = [...(files ?? [])];
    if (picker) picker.value = "";
    busy = true;
    sure = false;
    try {
      const more = await openAll(all, MAX_PAGES - pages.length);
      if (gone) return more.pages.forEach((p) => p.picture.close());
      pages = [...pages, ...more.pages];
      if (more.problem) app.toast(more.problem, "error");
    } finally {
      busy = false;
    }
  }

  async function send() {
    busy = true;
    try {
      const cuts = pages.map(cut);
      const read = await post<LabRead>("/api/labs/scan", { pictures: cuts.map((c) => c.slice(c.indexOf(",") + 1)) }, abort.signal);
      if (gone) return;
      if (!read.values.length && !read.open_lines.length) return app.toast("In diesem Ausschnitt wurden keine Laborwerte erkannt. Prüfe Rahmen und Schärfe.", "error");
      onread(read, cuts);
    } catch (e) {
      if (!gone) app.toast(e instanceof ApiError ? e.message : "Das Bild konnte nicht gelesen werden.", "error");
    } finally {
      busy = false;
    }
  }

  const parts: [Exclude<Part, "move">, string][] = [["nw", "links oben"], ["ne", "rechts oben"], ["sw", "links unten"], ["se", "rechts unten"]];
  const heading = (node: HTMLElement) => node.focus({ preventScroll: true });
</script>

<div class="stack" bind:this={list}>
  <section class="card">
    <h2 class="title" tabindex="-1" {@attach heading}>Nur die Tabelle auswählen</h2>
    <p class="small muted">Zieh den Rahmen an den Ecken so, dass nur die Werte darin stehen. <strong>Name, Geburtsdatum und Adresse bleiben draußen.</strong> Verschickt wird nur, was im Rahmen liegt.</p>
    {#if truncated}<p class="small warn">Nicht alle Seiten dieser PDF lassen sich anzeigen. Fehlt eine mit Werten, fotografiere sie und füge sie unten hinzu.</p>{/if}
  </section>

  {#each pages as p, i (p.id)}
    <section class="card" aria-label={`Seite ${i + 1}`}>
      <div class="card-head">
        <h3 class="title">Seite {i + 1}</h3>
        <span class="row">
          <button class="btn btn-sm" onclick={() => rotate(p)} disabled={busy}><Icon name="refresh" size={14} />Drehen</button>
          <button class="btn btn-sm leave" onclick={() => drop(p)} disabled={busy}><Icon name="x" size={14} />Weglassen</button>
        </span>
      </div>
      <div class="sheet">
        <canvas {@attach draw(p.picture)}></canvas>
        <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
        <div
          class="frame" role="group" tabindex="0" aria-label={`Rahmen auf Seite ${i + 1}, mit den Pfeiltasten verschieben`}
          style:left="{p.box.x * 100}%" style:top="{p.box.y * 100}%" style:width="{p.box.w * 100}%" style:height="{p.box.h * 100}%"
          onpointerdown={(e) => grab(e, p, "move")} onpointermove={pull} onpointerup={release} onpointercancel={release} onlostpointercapture={release}
          onkeydown={(e) => nudge(e, p, "move")}>
          {#each parts as [part, label] (part)}
            <button
              type="button" class={["corner", part]} aria-label={`Ecke ${label}, mit den Pfeiltasten verschieben`}
              onpointerdown={(e) => grab(e, p, part)} onkeydown={(e) => { e.stopPropagation(); nudge(e, p, part); }}></button>
          {/each}
        </div>
      </div>
    </section>
  {/each}

  <section class="card">
    {#if coach && !coach.ready}
      <p class="small">Zum Lesen von Bildern braucht Forma die KI. Richte sie zuerst unter <a href="/settings?tab=ai">Einstellungen</a> ein oder trage die Werte von Hand ein.</p>
    {:else}
      <label class="sure small"><input type="checkbox" bind:checked={sure} disabled={busy} /><span>Im Rahmen {pages.length > 1 ? "aller Seiten " : ""}stehen weder Name noch Geburtsdatum oder Adresse.</span></label>
      <p class="tiny faint">Mit dem Klick willigst du ein, dass {pages.length > 1 ? "diese Ausschnitte" : "dieser Ausschnitt"} mit deinen Blutwerten zum Abschreiben an {coach?.to ?? "den KI-Anbieter"} {pages.length > 1 ? "gehen" : "geht"} (Art. 9 DSGVO). Zwei Modelle lesen unabhängig voneinander; Unterschiede markiert Forma. Das kostet meist wenige Cent.</p>
    {/if}
    <div class="foot">
      <input bind:this={picker} type="file" accept="image/*" multiple class="sr-only" tabindex="-1" aria-label="Weitere Seite auswählen" onchange={(e) => add(e.currentTarget.files)} />
      {#if pages.length < MAX_PAGES}<button class="btn more" onclick={() => picker?.click()} disabled={busy}><Icon name="plus" size={14} />Weitere Seite</button>{/if}
      <button class="btn" onclick={oncancel}>Abbrechen</button>
      <button class="btn btn-primary" onclick={send} disabled={busy || !sure || !coach?.ready}>{#if busy}<Spinner size={14} />Wird gelesen …{:else}Auslesen{/if}</button>
    </div>
  </section>
</div>

<style>
  h2:focus {
    outline: none;
  }
  h2 {
    margin-bottom: 6px;
  }
  .warn {
    margin-top: 8px;
    color: var(--warn-text);
  }
  /* Holds the picture and nothing else: the frame is measured against this box. */
  .sheet {
    position: relative;
    width: fit-content;
    max-width: 100%;
    margin: 0 auto;
    overflow: hidden;
    border-radius: 10px;
    user-select: none;
  }
  canvas {
    display: block;
    max-width: 100%;
    max-height: 75vh;
  }
  .frame {
    position: absolute;
    border: 2px solid var(--c-load);
    box-shadow: 0 0 0 9999px rgba(0, 0, 0, 0.62);
    cursor: move;
    touch-action: pan-x pan-y pinch-zoom;
  }
  .corner {
    position: absolute;
    width: 44px;
    height: 44px;
    padding: 0;
    border: 0;
    background: none;
    touch-action: none;
  }
  .corner::after {
    content: "";
    position: absolute;
    inset: 13px;
    border: 2px solid #fff;
    border-radius: 50%;
    background: var(--c-load);
  }
  .nw {
    top: -23px;
    left: -23px;
    cursor: nwse-resize;
  }
  .ne {
    top: -23px;
    right: -23px;
    cursor: nesw-resize;
  }
  .sw {
    bottom: -23px;
    left: -23px;
    cursor: nesw-resize;
  }
  .se {
    right: -23px;
    bottom: -23px;
    cursor: nwse-resize;
  }
  .sure {
    display: flex;
    gap: 10px;
    align-items: baseline;
    margin-bottom: 10px;
  }
  .foot {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 10px;
    margin-top: 18px;
  }
  .more {
    margin-right: auto;
  }
</style>
