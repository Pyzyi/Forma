<script lang="ts">
  import { ApiError, get, post, put } from "../../api";
  import { app } from "../../app.svelte";
  import { n } from "../../format";
  import { EQUIPMENT, FIELD_LABELS, GOALS, LEVELS, SEX, SOURCE_LABEL, SPORTS, TONES } from "../../labels";
  import type { ProfileView } from "../../types";
  import SourceBadge from "../SourceBadge.svelte";
  import Spinner from "../Spinner.svelte";
  import Toggle from "../Toggle.svelte";

  type Kind = "date" | "number" | "int" | "choice" | "multi" | "text" | "bool";
  type Spec = { key: string; kind: Kind; unit?: string; step?: number; min?: number; max?: number; options?: Record<string, string> };

  const pick = (rec: Record<string, { label: string }>) => Object.fromEntries(Object.entries(rec).map(([k, v]) => [k, v.label]));

  const GROUPS: { title: string; hint: string; fields: Spec[] }[] = [
    {
      title: "Körper",
      hint: "Werte von Garmin werden automatisch übernommen. Eine manuelle Eingabe hat Vorrang, bis du sie zurücksetzt.",
      fields: [
        { key: "birth_date", kind: "date" },
        { key: "sex", kind: "choice", options: SEX },
        { key: "height_cm", kind: "number", unit: "cm", step: 0.5, min: 100, max: 250 },
        { key: "weight_kg", kind: "number", unit: "kg", step: 0.1, min: 30, max: 300 },
        { key: "body_fat_percent", kind: "number", unit: "%", step: 0.1, min: 3, max: 60 },
        { key: "target_weight_kg", kind: "number", unit: "kg", step: 0.1, min: 30, max: 300 },
        { key: "max_hr", kind: "int", unit: "bpm", min: 120, max: 230 },
        { key: "lactate_threshold_hr", kind: "int", unit: "bpm", min: 80, max: 220 },
        { key: "vo2max", kind: "number", step: 0.1, min: 10, max: 95 },
      ],
    },
    {
      title: "Training",
      hint: "Grundlage für Empfehlungen des Coaches.",
      fields: [
        { key: "experience_level", kind: "choice", options: pick(LEVELS) },
        { key: "training_years", kind: "number", unit: "Jahre", step: 0.5, min: 0, max: 60 },
        { key: "goals", kind: "multi", options: GOALS },
        { key: "sports", kind: "multi", options: SPORTS },
        { key: "days_per_week", kind: "int", unit: "Tage", min: 1, max: 7 },
        { key: "session_minutes", kind: "int", unit: "min", min: 15, max: 240 },
        { key: "equipment", kind: "choice", options: EQUIPMENT },
        { key: "sleep_goal_h", kind: "number", unit: "h", step: 0.25, min: 5, max: 11 },
      ],
    },
    {
      title: "Coach",
      hint: "Der Anzeigename bleibt lokal und wird nie an die KI übermittelt.",
      fields: [
        { key: "nickname", kind: "text" },
        { key: "coach_tone", kind: "choice", options: pick(TONES) },
        { key: "limitations", kind: "text" },
        { key: "share_limitations_with_ai", kind: "bool" },
      ],
    },
  ];

  let profile = $state<ProfileView | null>(null);
  let draft = $state<Record<string, unknown>>({});
  let unlocked = $state<Record<string, boolean>>({});
  let busy = $state(false);

  function fill(p: ProfileView) {
    profile = p;
    const d: Record<string, unknown> = {};
    for (const [k, f] of Object.entries(p.fields)) d[k] = Array.isArray(f.value) ? [...f.value] : f.value;
    draft = d;
    unlocked = {};
  }

  $effect(() => {
    get<ProfileView>("/api/profile").then(fill, (e) => app.toast(e instanceof ApiError ? e.message : "Profil konnte nicht geladen werden.", "error"));
  });

  const norm = (v: unknown) => (v === "" || v === undefined ? null : v);
  const changed = $derived.by(() => {
    if (!profile) return [] as string[];
    return Object.keys(draft).filter((k) => JSON.stringify(norm(draft[k])) !== JSON.stringify(norm(profile!.fields[k]?.value)));
  });

  /** A synced value is shown read-only until the user decides to override it. */
  function locked(key: string): boolean {
    const f = profile?.fields[key];
    return !!f && f.source !== null && f.source !== "manual" && f.value !== null && !unlocked[key];
  }

  function display(spec: Spec, v: unknown): string {
    if (v === null || v === undefined || v === "") return "–";
    if (spec.kind === "date") return new Date(`${v}T12:00:00`).toLocaleDateString("de-DE");
    if (spec.kind === "choice") return spec.options?.[String(v)] ?? String(v);
    if (typeof v === "number") return `${n(v, Number.isInteger(v) ? 0 : 1)}${spec.unit ? ` ${spec.unit}` : ""}`;
    return String(v);
  }

  function toggleMulti(key: string, value: string) {
    const list = (draft[key] as string[] | null) ?? [];
    draft[key] = list.includes(value) ? list.filter((x) => x !== value) : [...list, value];
  }

  async function save() {
    busy = true;
    try {
      const values = Object.fromEntries(changed.map((k) => [k, norm(draft[k])]));
      fill(await put<ProfileView>("/api/profile", { values }));
      app.toast("Profil gespeichert", "success");
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Speichern fehlgeschlagen.", "error");
    } finally {
      busy = false;
    }
  }

  async function reset(key: string) {
    try {
      fill(await post<ProfileView>("/api/profile/reset", { field: key }));
      app.toast(`${FIELD_LABELS[key]}: synchronisierter Wert wird verwendet`, "success");
    } catch (e) {
      app.toast(e instanceof ApiError ? e.message : "Zurücksetzen fehlgeschlagen.", "error");
    }
  }
</script>

{#if !profile}
  <div class="skeleton sk"></div>
{:else}
  {#each GROUPS as g (g.title)}
    <section class="card group">
      <div class="g-head">
        <h2 class="title">{g.title}</h2>
        <p class="tiny faint">{g.hint}</p>
      </div>
      {#each g.fields as spec (spec.key)}
        {const f = $derived(profile.fields[spec.key])}
        <div class={["frow", { wide: spec.kind === "multi" || spec.key === "limitations" }]}>
          <div class="flabel">
            <label for={`pf-${spec.key}`}>{FIELD_LABELS[spec.key] ?? spec.key}</label>
            <div class="meta">
              <SourceBadge source={f?.source} />
              {#if f?.overridden}
                <button class="link-btn" onclick={() => reset(spec.key)} title="Manuellen Wert entfernen">
                  {SOURCE_LABEL[f.synced_source ?? ""] ?? "Sync"}: {display(spec, f.synced_value)} · zurücksetzen
                </button>
              {/if}
            </div>
          </div>
          <div class="fctl">
            {#if locked(spec.key)}
              <div class="locked">
                <span class="num">{display(spec, f?.value)}</span>
                <button class="btn btn-sm btn-ghost" onclick={() => (unlocked[spec.key] = true)}>Überschreiben</button>
              </div>
            {:else if spec.kind === "date"}
              <input id={`pf-${spec.key}`} class="input" type="date" max={new Date().toISOString().slice(0, 10)} bind:value={draft[spec.key]} />
            {:else if spec.kind === "number" || spec.kind === "int"}
              <div class="input-suffix">
                <input
                  id={`pf-${spec.key}`}
                  class="input num"
                  type="number"
                  inputmode="decimal"
                  step={spec.step ?? 1}
                  min={spec.min}
                  max={spec.max}
                  bind:value={draft[spec.key]}
                />
                {#if spec.unit}<span>{spec.unit}</span>{/if}
              </div>
            {:else if spec.kind === "choice"}
              <select id={`pf-${spec.key}`} class="select" bind:value={draft[spec.key]}>
                <option value={null}>–</option>
                {#each Object.entries(spec.options ?? {}) as [value, label] (value)}<option {value}>{label}</option>{/each}
              </select>
            {:else if spec.kind === "multi"}
              <div class="chips" id={`pf-${spec.key}`}>
                {#each Object.entries(spec.options ?? {}) as [value, label] (value)}
                  <button type="button" class="chip" aria-pressed={((draft[spec.key] as string[] | null) ?? []).includes(value)} onclick={() => toggleMulti(spec.key, value)}>{label}</button>
                {/each}
              </div>
            {:else if spec.kind === "bool"}
              <Toggle
                checked={Boolean(draft[spec.key])}
                label="Mit dem KI-Coach teilen"
                hint="Nur dann wird der Text zu Einschränkungen übermittelt."
                onchange={(v) => (draft[spec.key] = v)}
              />
            {:else if spec.key === "limitations"}
              <textarea id={`pf-${spec.key}`} class="textarea" maxlength="500" placeholder="z. B. Knieprobleme links, keine Überkopfübungen" bind:value={draft[spec.key]}></textarea>
            {:else}
              <input id={`pf-${spec.key}`} class="input" maxlength="40" bind:value={draft[spec.key]} />
            {/if}
          </div>
        </div>
      {/each}
    </section>
  {/each}

  <div class={["savebar", { show: changed.length > 0 }]} aria-hidden={changed.length === 0}>
    <span class="small">{changed.length} {changed.length === 1 ? "Änderung" : "Änderungen"}</span>
    <div class="row">
      <button class="btn btn-sm btn-ghost" onclick={() => profile && fill(profile)} tabindex={changed.length ? 0 : -1}>Verwerfen</button>
      <button class="btn btn-sm btn-primary" onclick={save} disabled={busy} tabindex={changed.length ? 0 : -1}>{#if busy}<Spinner />{/if} Speichern</button>
    </div>
  </div>
{/if}

<style>
  .sk {
    height: 420px;
  }
  .group {
    margin-bottom: var(--s-4);
    padding-bottom: 8px;
  }
  .g-head {
    margin-bottom: 8px;
  }
  .g-head p {
    margin-top: 4px;
  }
  .frow {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr);
    gap: 16px;
    align-items: center;
    padding: 14px 0;
    border-top: 1px solid var(--line);
  }
  .frow.wide {
    grid-template-columns: 1fr;
    gap: 10px;
  }
  .flabel {
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
  }
  .flabel label {
    font-size: 14px;
    font-weight: 550;
  }
  .meta {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .meta:empty {
    display: none;
  }
  .link-btn {
    border: 0;
    background: none;
    padding: 0;
    font: inherit;
    font-size: 12px;
    color: var(--text-3);
    cursor: pointer;
    text-decoration: underline;
    text-underline-offset: 2px;
  }
  .link-btn:hover {
    color: var(--text);
  }
  .locked {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    height: 42px;
    padding: 0 6px 0 14px;
    border-radius: var(--r-md);
    background: var(--fill);
    font-weight: 600;
  }
  .savebar {
    position: sticky;
    bottom: 20px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 10px 10px 20px;
    border-radius: 999px;
    background: var(--card-strong);
    border: 1px solid var(--line-strong);
    box-shadow: 0 12px 40px rgba(0, 0, 0, 0.35);
    opacity: 0;
    transform: translateY(12px);
    pointer-events: none;
    transition: opacity 0.2s var(--ease), transform 0.2s var(--ease);
    max-width: 460px;
    margin: 0 auto;
    z-index: 5;
  }
  .savebar.show {
    opacity: 1;
    transform: none;
    pointer-events: auto;
  }
  @media (max-width: 640px) {
    .frow {
      grid-template-columns: 1fr;
      gap: 10px;
    }
    .savebar {
      bottom: 96px;
    }
  }
</style>
