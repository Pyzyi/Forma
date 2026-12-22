<script lang="ts">
  import { onMount } from "svelte";
  import { ApiError, get, post, put } from "../lib/api";
  import { app } from "../lib/app.svelte";
  import { INSIGHT_DATA, NOT_SHARED, NUTRITION_DATA, PLAN_DATA, SHARED_DATA, recipients } from "../lib/consent";
  import { n } from "../lib/format";
  import { EQUIPMENT, FIELD_LABELS, GOALS, LEVELS, SEX, SPORTS, TONES } from "../lib/labels";
  import type { AiModel, Connections, ProfileView } from "../lib/types";
  import Icon from "../lib/components/Icon.svelte";
  import InsecureNotice from "../lib/components/InsecureNotice.svelte";
  import Logo from "../lib/components/Logo.svelte";
  import Segmented from "../lib/components/Segmented.svelte";
  import SharedData from "../lib/components/SharedData.svelte";
  import SourceBadge from "../lib/components/SourceBadge.svelte";
  import Spinner from "../lib/components/Spinner.svelte";
  import Toggle from "../lib/components/Toggle.svelte";

  let { onfinish }: { onfinish: () => void } = $props();

  type Step = "account" | "garmin" | "hevy" | "body" | "training" | "coach" | "done";
  const needsAccount = !app.auth?.has_user;
  const steps: Step[] = [...(needsAccount ? (["account"] as Step[]) : []), "garmin", "hevy", "body", "training", "coach", "done"];
  let index = $state(0);
  const step = $derived(steps[index]);
  let busy = $state(false);
  let error = $state<string | null>(null);

  // --- account
  let setupCode = $state("");
  let pw = $state("");
  let pw2 = $state("");
  const strength = $derived.by(() => {
    let s = 0;
    if (pw.length >= 12) s++;
    if (pw.length >= 16) s++;
    if (/[A-Z]/.test(pw) && /[a-z]/.test(pw)) s++;
    if (/\d/.test(pw) && /[^A-Za-z0-9]/.test(pw)) s++;
    return s;
  });

  // --- connections
  let conns = $state<Connections | null>(null);
  let garminKey = $state("");
  let detected = $state<string[]>([]);
  let hevyKey = $state("");

  // --- profile
  let profile = $state<ProfileView | null>(null);
  let editing = $state<Record<string, boolean>>({});
  let form = $state<Record<string, unknown>>({
    nickname: "",
    birth_date: "",
    sex: "",
    height_cm: null,
    weight_kg: null,
    body_fat_percent: null,
    max_hr: null,
    experience_level: "intermediate",
    training_years: 2,
    goals: [] as string[],
    sports: ["strength"] as string[],
    days_per_week: 4,
    session_minutes: 60,
    equipment: "gym",
    sleep_goal_h: 8,
    target_weight_kg: null,
    limitations: "",
    share_limitations_with_ai: false,
    coach_tone: "direct",
  });

  // --- coach
  let orKey = $state("");
  let models = $state<AiModel[]>([]);
  let model = $state("");
  let zdr = $state(true);
  let onlyMistral = $state(true);
  let consent = $state(false);
  let consented = $state(false);
  $effect(() => {
    if (step === "done") get<{ ai_consent: boolean }>("/api/settings").then((s) => (consented = s.ai_consent), () => {});
  });
  let aiConnected = $state(false);

  onMount(async () => {
    if (!needsAccount) await refreshConnections();
  });

  async function refreshConnections() {
    try {
      conns = await get<Connections>("/api/connections");
      aiConnected = conns.openrouter.connected;
    } catch {
      /* ignore */
    }
  }

  async function loadProfile() {
    profile = await get<ProfileView>("/api/profile");
    for (const [k, f] of Object.entries(profile.fields)) {
      if (f.source === "manual" && f.value !== null) form[k] = f.value;
    }
  }

  function next() {
    error = null;
    index = Math.min(index + 1, steps.length - 1);
    if (steps[index] === "body" || steps[index] === "training") loadProfile().catch(() => {});
    window.scrollTo({ top: 0 });
  }
  function back() {
    error = null;
    index = Math.max(index - 1, needsAccount && app.auth?.has_user ? 1 : 0);
  }

  async function run(fn: () => Promise<void>) {
    busy = true;
    error = null;
    try {
      await fn();
    } catch (e) {
      error = e instanceof ApiError ? e.message : "Unerwarteter Fehler.";
    } finally {
      busy = false;
    }
  }

  const createAccount = () =>
    run(async () => {
      if (pw !== pw2) throw new ApiError(400, "Die Passwörter stimmen nicht überein.");
      const res = await post<{ csrf_token: string }>("/api/auth/setup", { setup_code: setupCode, password: pw });
      app.setSession(res.csrf_token);
      pw = pw2 = "";
      if (app.auth) app.auth = { ...app.auth, has_user: true, authenticated: true };
      await refreshConnections();
      next();
    });

  const connectGarmin = () =>
    run(async () => {
      const res = await post<{ status: string; detected?: string[] }>("/api/connections/garmin", { api_key: garminKey.trim() });
      garminKey = ""; // kept after an error, so it need not be pasted again
      detected = res.detected ?? [];
      await refreshConnections();
    });

  const connectHevy = () =>
    run(async () => {
      await post("/api/connections/hevy", { api_key: hevyKey });
      hevyKey = "";
      await refreshConnections();
      next();
    });

  const BODY_FIELDS = ["birth_date", "sex", "height_cm", "weight_kg", "body_fat_percent", "max_hr"] as const;
  const TRAINING_FIELDS = [
    "experience_level", "training_years", "goals", "sports", "days_per_week", "session_minutes", "equipment",
    "sleep_goal_h", "target_weight_kg", "limitations", "share_limitations_with_ai", "coach_tone",
  ] as const;

  function synced(field: string): boolean {
    const f = profile?.fields[field];
    return !!f && f.value !== null && f.source !== "manual" && !editing[field];
  }

  function cleanValue(v: unknown): unknown {
    if (v === "" || v === undefined) return null;
    return v;
  }

  const saveBody = () =>
    run(async () => {
      const values: Record<string, unknown> = {};
      for (const f of BODY_FIELDS) if (!synced(f)) values[f] = cleanValue(form[f]);
      if (form.nickname) values.nickname = form.nickname;
      const required = ["birth_date", "sex", "height_cm", "weight_kg"].filter((f) => !synced(f) && values[f] === null);
      if (required.length) throw new ApiError(400, `Bitte ausfüllen: ${required.map((f) => FIELD_LABELS[f]).join(", ")}`);
      profile = await put<ProfileView>("/api/profile", { values });
      next();
    });

  const saveTraining = () =>
    run(async () => {
      if (!(form.goals as string[]).length) throw new ApiError(400, "Bitte mindestens ein Ziel wählen.");
      const values: Record<string, unknown> = {};
      for (const f of TRAINING_FIELDS) values[f] = cleanValue(form[f]);
      profile = await put<ProfileView>("/api/profile", { values });
      next();
    });

  const connectAi = () =>
    run(async () => {
      const res = await post<{ models: AiModel[] }>("/api/connections/openrouter", { api_key: orKey });
      orKey = "";
      models = res.models;
      model = models[0]?.id ?? "";
      aiConnected = true;
    });

  const saveAi = () =>
    run(async () => {
      if (aiConnected) {
        if (!consent) throw new ApiError(400, "Ohne Einwilligung kann der Coach keine Daten auswerten.");
        await put("/api/settings", { ai_model: model || undefined, ai_zdr: zdr, ai_only_mistral: onlyMistral, ai_consent: true, ai_share_plan: true, ai_share_nutrition: true, ai_share_insights: true });
      }
      next();
    });

  // Also withdraws a consent given earlier in this onboarding (e.g. before a reload).
  const skipConsent = () =>
    run(async () => {
      await put("/api/settings", { ai_consent: false });
      consent = false;
      next();
    });

  const finish = () =>
    run(async () => {
      await post("/api/onboarding/complete");
      app.toast("Erste Synchronisation läuft im Hintergrund", "info");
      onfinish();
    });

  function toggleIn(field: "goals" | "sports", value: string) {
    const list = form[field] as string[];
    form[field] = list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
  }

  const STEP_META: Record<Step, { eyebrow: string; title: string; text: string }> = {
    account: { eyebrow: "Sicherheit", title: "Schütze deine Daten", text: "Lege ein Passwort für diese Instanz fest. Gesundheitsdaten werden verschlüsselt auf deinem Server gespeichert." },
    garmin: { eyebrow: "Datenquelle 1", title: "Garmin verbinden", text: "Über Garmins offizielle Personal API: Schlaf, HRV, Ruhepuls, Body Battery, VO2max, Aktivitäten und Gewicht." },
    hevy: { eyebrow: "Datenquelle 2", title: "Hevy verbinden", text: "Alle Krafttrainings mit Übungen, Sätzen und Gewichten – zusammengeführt mit den Pulsdaten deiner Uhr." },
    body: { eyebrow: "Profil", title: "Deine Körperdaten", text: "Was Garmin bereits liefert, ist übernommen. Ergänze nur, was fehlt." },
    training: { eyebrow: "Profil", title: "Training & Ziele", text: "Damit dein Coach Empfehlungen geben kann, die zu dir passen." },
    coach: { eyebrow: "Optional", title: "KI-Coach aktivieren", text: "Mistral-Modelle über OpenRouter – mit strengen Datenschutz-Vorgaben. Jederzeit später einrichtbar." },
    done: { eyebrow: "Fertig", title: "Alles bereit", text: "Forma synchronisiert jetzt deine Historie. Das dauert beim ersten Mal einige Minuten." },
  };
  const meta = $derived(STEP_META[step]);
  const progressSteps = $derived(steps.filter((s) => s !== "done"));
</script>

<div class="onb">
  <header class="top">
    <Logo />
    <div class="progress" aria-label={`Schritt ${Math.min(index + 1, progressSteps.length)} von ${progressSteps.length}`}>
      {#each progressSteps as s, i (s)}
        <span class={["seg", { done: i < index, current: i === index }]}></span>
      {/each}
    </div>
  </header>

  {#key step}
    <section class="content fade-up">
      <p class="eyebrow">{meta.eyebrow}</p>
      <h1 class="title-xl">{meta.title}</h1>
      <p class="lead muted">{meta.text}</p>
      {#if ["account", "garmin", "hevy", "coach"].includes(step)}<InsecureNotice />{/if}

      {#if step === "account"}
        <div class="stack">
          <div class="note">
            <Icon name="info" size={16} />
            <p class="small">Den <strong>Setup-Code</strong> findest du im Log des Containers (ZimaOS: App → Einstellungen → Logs). Er verhindert, dass jemand anderes im Netzwerk die Instanz übernimmt.</p>
          </div>
          <div class="field">
            <label for="code">Setup-Code</label>
            <input id="code" class="input mono" placeholder="XXXXXX-XXXXXX-XXXXXX" autocomplete="off" spellcheck="false" bind:value={setupCode} maxlength="40" />
          </div>
          <div class="field">
            <label for="pw">Passwort</label>
            <input id="pw" class="input" type="password" autocomplete="new-password" bind:value={pw} maxlength="256" />
            <div class="meter" aria-hidden="true">
              {#each [0, 1, 2, 3] as i (i)}<span class={{ on: strength > i, s1: strength <= 1, s2: strength === 2 || strength === 3, s4: strength === 4 }}></span>{/each}
            </div>
            <p class="hint">Mindestens 12 Zeichen. Eine Passphrase aus mehreren Wörtern ist ideal; häufige Passwörter werden abgelehnt.</p>
          </div>
          <div class="field">
            <label for="pw2">Passwort wiederholen</label>
            <input id="pw2" class="input" type="password" autocomplete="new-password" bind:value={pw2} maxlength="256" />
          </div>
        </div>
      {:else if step === "garmin"}
        {#if conns?.garmin.connected}
          <div class="success-card">
            <span class="check"><Icon name="check" size={18} /></span>
            <div class="grow">
              <p class="title">Garmin ist verbunden</p>
              {#if detected.length}
                <p class="small muted">Übernommen: {detected.map((f) => FIELD_LABELS[f] ?? f).join(", ")}</p>
              {:else}<p class="small muted">Deine Daten werden nach dem Onboarding synchronisiert.</p>{/if}
            </div>
          </div>
        {:else}
          <ol class="steps small">
            <li>Öffne in Garmin Connect <a href="https://connect.garmin.com/app/settings/personalApiToken" target="_blank" rel="noopener noreferrer">Einstellungen → Personal API</a>.</li>
            <li>Erstelle einen neuen API-Schlüssel und wähle eine Laufzeit (z.&nbsp;B. 1 Jahr).</li>
            <li>Kopiere den Schlüssel – Garmin zeigt ihn nur einmal an – und füge ihn hier ein.</li>
          </ol>
          <div class="field">
            <label for="gkey">Garmin API-Schlüssel</label>
            <input id="gkey" class="input mono" type="password" autocomplete="off" spellcheck="false" bind:value={garminKey} maxlength="1024" />
            <p class="hint">Forma braucht weder dein Garmin-Passwort noch deine E-Mail. Der Schlüssel wird mit AES-256-GCM verschlüsselt gespeichert und kann in Garmin Connect jederzeit widerrufen werden.</p>
          </div>
          <div class="note">
            <Icon name="shield" size={16} />
            <p class="small">Die Garmin Personal API ist für die private, nicht-kommerzielle Nutzung gedacht. Du entscheidest selbst, ob Daten an den optionalen KI-Coach gehen.</p>
          </div>
        {/if}
      {:else if step === "hevy"}
        {#if conns?.hevy.connected}
          <div class="success-card">
            <span class="check"><Icon name="check" size={18} /></span>
            <div class="grow"><p class="title">Hevy ist verbunden</p><p class="small muted">Workouts werden beim ersten Sync importiert.</p></div>
          </div>
        {:else}
          <div class="field">
            <label for="hevy">Hevy API-Key</label>
            <input id="hevy" class="input mono" autocomplete="off" spellcheck="false" placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx" bind:value={hevyKey} maxlength="256" />
            <p class="hint">In der Hevy-App: Profil → Einstellungen → Developer API (Hevy Pro erforderlich). Der Key wird mit AES-256 verschlüsselt gespeichert.</p>
          </div>
        {/if}
      {:else if step === "body" && profile}
        <div class="stack">
          <div class="field">
            <label for="nick">Wie dürfen wir dich nennen? <span class="faint">(optional, bleibt lokal)</span></label>
            <input id="nick" class="input" bind:value={form.nickname} maxlength="40" />
          </div>
          {#each BODY_FIELDS as f (f)}
            {#if synced(f)}
              <div class="detected">
                <div class="grow">
                  <p class="label">{FIELD_LABELS[f]}</p>
                  <p class="val num">
                    {#if f === "sex"}{SEX[profile.fields[f].value as string] ?? "–"}
                    {:else if f === "birth_date"}{new Date(String(profile.fields[f].value) + "T12:00:00").toLocaleDateString("de-DE")}
                    {:else}{typeof profile.fields[f].value === "number" ? n(profile.fields[f].value as number, (profile.fields[f].value as number) % 1 ? 1 : 0) : profile.fields[f].value}
                      {f === "height_cm" ? "cm" : f === "weight_kg" ? "kg" : f === "body_fat_percent" ? "%" : "bpm"}{/if}
                  </p>
                </div>
                <SourceBadge source={profile.fields[f].source} />
                <button class="btn btn-ghost btn-sm" type="button" onclick={() => { editing[f] = true; form[f] = profile?.fields[f].value ?? null; }}>Ändern</button>
              </div>
            {:else if f === "sex"}
              <div class="field">
                <span class="label">{FIELD_LABELS[f]}</span>
                <div class="chips">
                  {#each Object.entries(SEX) as [k, label] (k)}
                    <button type="button" class="chip" aria-pressed={form.sex === k} onclick={() => (form.sex = k)}>{label}</button>
                  {/each}
                </div>
              </div>
            {:else if f === "birth_date"}
              <div class="field">
                <label for={f}>{FIELD_LABELS[f]}</label>
                <input id={f} class="input" type="date" bind:value={form.birth_date} />
              </div>
            {:else}
              <div class="field">
                <label for={f}>{FIELD_LABELS[f]} {#if f === "body_fat_percent" || f === "max_hr"}<span class="faint">(optional)</span>{/if}</label>
                <div class="input-suffix">
                  <input id={f} class="input num" type="number" step={f === "max_hr" ? 1 : 0.1} bind:value={form[f]} />
                  <span>{f === "height_cm" ? "cm" : f === "weight_kg" ? "kg" : f === "body_fat_percent" ? "%" : "bpm"}</span>
                </div>
                {#if f === "max_hr"}<p class="hint">Leer lassen, wenn unbekannt – Forma schätzt sie dann.</p>{/if}
              </div>
            {/if}
          {/each}
        </div>
      {:else if step === "training"}
        <div class="stack gap-lg">
          <div class="field">
            <span class="label">Trainingserfahrung</span>
            <div class="cards">
              {#each Object.entries(LEVELS) as [k, l] (k)}
                <button type="button" class="opt" aria-pressed={form.experience_level === k} onclick={() => (form.experience_level = k)}>
                  <span class="opt-title">{l.label}</span><span class="opt-hint">{l.hint}</span>
                </button>
              {/each}
            </div>
          </div>
          <div class="field">
            <span class="label">Ziele</span>
            <div class="chips">
              {#each Object.entries(GOALS) as [k, label] (k)}
                <button type="button" class="chip" aria-pressed={(form.goals as string[]).includes(k)} onclick={() => toggleIn("goals", k)}>{label}</button>
              {/each}
            </div>
          </div>
          <div class="field">
            <span class="label">Sportarten</span>
            <div class="chips">
              {#each Object.entries(SPORTS) as [k, label] (k)}
                <button type="button" class="chip" aria-pressed={(form.sports as string[]).includes(k)} onclick={() => toggleIn("sports", k)}>{label}</button>
              {/each}
            </div>
          </div>
          <div class="form-grid">
            <div class="field span-2">
              <span class="label">Trainingstage pro Woche</span>
              <Segmented label="Tage pro Woche" bind:value={form.days_per_week as number} options={[1, 2, 3, 4, 5, 6, 7].map((d) => ({ value: d, label: String(d) }))} />
            </div>
            <div class="field span-2">
              <span class="label">Dauer pro Einheit</span>
              <Segmented label="Dauer" bind:value={form.session_minutes as number} options={[30, 45, 60, 75, 90, 120].map((d) => ({ value: d, label: `${d}′` }))} />
            </div>
            <div class="field">
              <label for="years">Trainingsjahre</label>
              <input id="years" class="input num" type="number" min="0" max="60" step="0.5" bind:value={form.training_years} />
            </div>
            <div class="field">
              <label for="sleep">Schlafziel</label>
              <div class="input-suffix"><input id="sleep" class="input num" type="number" min="5" max="11" step="0.5" bind:value={form.sleep_goal_h} /><span>h</span></div>
            </div>
            <div class="field">
              <label for="equip">Equipment</label>
              <select id="equip" class="select" bind:value={form.equipment}>
                {#each Object.entries(EQUIPMENT) as [k, label] (k)}<option value={k}>{label}</option>{/each}
              </select>
            </div>
            <div class="field">
              <label for="tw">Zielgewicht <span class="faint">(optional)</span></label>
              <div class="input-suffix"><input id="tw" class="input num" type="number" step="0.1" bind:value={form.target_weight_kg} /><span>kg</span></div>
            </div>
          </div>
          <div class="field">
            <span class="label">Coaching-Stil</span>
            <div class="cards three">
              {#each Object.entries(TONES) as [k, t] (k)}
                <button type="button" class="opt" aria-pressed={form.coach_tone === k} onclick={() => (form.coach_tone = k)}>
                  <span class="opt-title">{t.label}</span><span class="opt-hint">{t.hint}</span>
                </button>
              {/each}
            </div>
          </div>
          <div class="field">
            <label for="lim">Verletzungen & Einschränkungen <span class="faint">(optional)</span></label>
            <textarea id="lim" class="textarea" maxlength="500" placeholder="z. B. Schulter links empfindlich bei Überkopfdrücken" bind:value={form.limitations}></textarea>
          </div>
          <Toggle bind:checked={form.share_limitations_with_ai as boolean} label="Einschränkungen mit dem KI-Coach teilen" hint="Standardmäßig aus. Nur mit deiner Freigabe wird dieser Text übermittelt." />
        </div>
      {:else if step === "coach"}
        <div class="stack">
          <div class="flow">
            <div class="flow-item"><Icon name="database" size={16} /><span>Dein Server</span></div>
            <span class="flow-line"></span>
            <div class="flow-item"><Icon name="shield" size={16} /><span>OpenRouter</span></div>
            <span class="flow-line"></span>
            <div class="flow-item"><Icon name="sparkle" size={16} /><span>Mistral AI</span></div>
          </div>
          <ul class="facts small">
            <li><Icon name="check" size={14} /> Ein begrenzter Auszug: Tageswerte der letzten 14 Tage, letzte Einheiten und Bestwerte – nicht dein Name, keine GPS-Daten.</li>
            <li><Icon name="check" size={14} /> Nur Anbieter ohne Training auf deinen Daten; Zero Data Retention ist voreingestellt.</li>
            <li><Icon name="check" size={14} /> Du siehst vorab exakt, welche Daten gesendet würden.</li>
          </ul>
          {#if !aiConnected}
            <div class="field">
              <label for="or">OpenRouter API-Key</label>
              <input id="or" class="input mono" autocomplete="off" spellcheck="false" placeholder="sk-or-v1-…" bind:value={orKey} maxlength="256" />
              <p class="hint">Erstellbar unter openrouter.ai → Keys. Empfehlung: Ausgabelimit für den Key setzen.</p>
            </div>
          {:else}
            {#if models.length}
              <div class="field">
                <label for="model">Modell</label>
                <select id="model" class="select" bind:value={model}>
                  {#each models as m (m.id)}<option value={m.id}>{m.name.replace(/^Mistral:\s*/, "")} · {n(m.price_in, 2)} $ / {n(m.price_out, 2)} $ pro 1 Mio. Tokens</option>{/each}
                </select>
              </div>
            {/if}
            <div class="card stack tight">
              <Toggle bind:checked={zdr} onchange={() => (consent = false)} label="Zero Data Retention erzwingen" hint="Nur Endpunkte, die Anfragen nicht speichern." />
              <hr class="divider" />
              <Toggle bind:checked={onlyMistral} onchange={() => (consent = false)} label="Nur Mistral AI als Anbieter" hint="Keine Weiterleitung an Drittanbieter-Hosts." />
            </div>
            <label class="consent">
              <input type="checkbox" bind:checked={consent} />
              <span class="small">Ich willige ausdrücklich ein, dass folgende Daten zur Erstellung von Empfehlungen an {recipients(onlyMistral, zdr)} übermittelt werden: {SHARED_DATA}; {PLAN_DATA}; {NUTRITION_DATA}; {INSIGHT_DATA} (Art. 9 Abs. 2 lit. a DSGVO). Die Einwilligung kann ich jederzeit in den Einstellungen widerrufen.</span>
            </label>
            <p class="hint">{NOT_SHARED} Die Einwilligung ist freiwillig; ohne sie funktioniert alles außer dem Coach.</p>
            <div><SharedData /></div>
          {/if}
        </div>
      {:else if step === "done"}
        <div class="summary">
          {#each [{ label: "Garmin", ok: conns?.garmin.connected }, { label: "Hevy", ok: conns?.hevy.connected }, { label: "KI-Coach", ok: aiConnected && consented, missing: aiConnected ? "Einwilligung fehlt" : undefined }] as item (item.label)}
            <div class="sum-row">
              <span class={["sum-ico", { ok: item.ok }]}><Icon name={item.ok ? "check" : "x"} size={14} /></span>
              <span class="grow">{item.label}</span>
              <span class="small faint">{item.ok ? "verbunden" : ("missing" in item && item.missing) || "nicht verbunden"}</span>
            </div>
          {/each}
        </div>
      {/if}

      {#if error}<p class="error-text" role="alert">{error}</p>{/if}

      <div class="actions">
        {#if index > 0 && step !== "done" && !(needsAccount && index === 1)}
          <button class="btn btn-ghost" type="button" onclick={back} disabled={busy}><Icon name="chevronLeft" size={16} /> Zurück</button>
        {/if}
        <span class="grow"></span>
        {#if step === "account"}
          <button class="btn btn-primary btn-lg" type="button" disabled={busy || pw.length < 12 || !setupCode} onclick={createAccount}>{#if busy}<Spinner />{/if} Konto erstellen</button>
        {:else if step === "garmin"}
          {#if conns?.garmin.connected}
            <button class="btn btn-primary btn-lg" type="button" onclick={next}>Weiter <Icon name="chevronRight" size={16} /></button>
          {:else}
            <button class="btn btn-ghost" type="button" onclick={next} disabled={busy}>Überspringen</button>
            <button class="btn btn-primary btn-lg" type="button" disabled={busy || garminKey.trim().length < 16} onclick={connectGarmin}>{#if busy}<Spinner />{/if} Verbinden</button>
          {/if}
        {:else if step === "hevy"}
          {#if conns?.hevy.connected}
            <button class="btn btn-primary btn-lg" type="button" onclick={next}>Weiter <Icon name="chevronRight" size={16} /></button>
          {:else}
            <button class="btn btn-ghost" type="button" onclick={next} disabled={busy || !conns?.garmin.connected} title={conns?.garmin.connected ? "" : "Mindestens eine Datenquelle nötig"}>Überspringen</button>
            <button class="btn btn-primary btn-lg" type="button" disabled={busy || hevyKey.length < 16} onclick={connectHevy}>{#if busy}<Spinner />{/if} Verbinden</button>
          {/if}
        {:else if step === "body"}
          <button class="btn btn-primary btn-lg" type="button" disabled={busy || !profile} onclick={saveBody}>{#if busy}<Spinner />{/if} Weiter</button>
        {:else if step === "training"}
          <button class="btn btn-primary btn-lg" type="button" disabled={busy} onclick={saveTraining}>{#if busy}<Spinner />{/if} Weiter</button>
        {:else if step === "coach"}
          {#if !aiConnected}
            <button class="btn btn-ghost" type="button" onclick={next} disabled={busy}>Später</button>
            <button class="btn btn-primary btn-lg" type="button" disabled={busy || orKey.length < 10} onclick={connectAi}>{#if busy}<Spinner />{/if} Prüfen</button>
          {:else}
            <button class="btn btn-ghost" type="button" onclick={skipConsent} disabled={busy}>Ohne Einwilligung fortfahren</button>
            <button class="btn btn-primary btn-lg" type="button" disabled={busy || !consent} onclick={saveAi}>{#if busy}<Spinner />{/if} Weiter</button>
          {/if}
        {:else if step === "done"}
          <button class="btn btn-primary btn-lg" type="button" disabled={busy} onclick={finish}>{#if busy}<Spinner />{/if} Dashboard öffnen</button>
        {/if}
      </div>
    </section>
  {/key}
</div>

<style>
  .steps {
    margin: 0;
    padding-left: 18px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .steps a {
    color: var(--text);
    text-decoration: underline;
    text-underline-offset: 3px;
  }
  .onb {
    min-height: 100dvh;
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 28px 20px 64px;
  }
  .top {
    width: min(640px, 100%);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 24px;
    margin-bottom: 56px;
  }
  .progress {
    display: flex;
    gap: 6px;
    flex: 1;
    max-width: 260px;
  }
  .seg {
    flex: 1;
    height: 4px;
    border-radius: 2px;
    background: var(--fill-2);
    transition: background 0.3s;
  }
  .seg.done {
    background: var(--text-2);
  }
  .seg.current {
    background: var(--inverse);
  }
  .content {
    width: min(560px, 100%);
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .lead {
    font-size: 16px;
    margin-bottom: 18px;
  }
  .gap-lg {
    gap: 26px;
  }
  .mono {
    font-family: ui-monospace, "SF Mono", Menlo, monospace;
    letter-spacing: 0.02em;
  }
  .note {
    display: flex;
    gap: 12px;
    padding: 14px 16px;
    border-radius: var(--r-md);
    background: var(--fill);
    border: 1px solid var(--line);
    color: var(--text-2);
  }
  .note :global(svg) {
    margin-top: 2px;
    flex: none;
    color: var(--c-hrv);
  }
  .meter {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 4px;
    margin-top: 2px;
  }
  .meter span {
    height: 3px;
    border-radius: 2px;
    background: var(--fill-2);
  }
  .meter span.on.s1 {
    background: var(--c-poor);
  }
  .meter span.on.s2 {
    background: var(--c-fair);
  }
  .meter span.on.s4 {
    background: var(--c-good);
  }
  .success-card,
  .detected {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 14px 16px;
    border-radius: var(--r-md);
    background: var(--card);
    border: 1px solid var(--line);
  }
  .check {
    width: 34px;
    height: 34px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: color-mix(in srgb, var(--c-good) 18%, transparent);
    color: var(--good-text);
    flex: none;
  }
  .detected .val {
    font-size: 16px;
    font-weight: 600;
  }
  .cards {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 10px;
  }
  .cards.three {
    grid-template-columns: repeat(3, 1fr);
  }
  .opt {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
    padding: 14px 16px;
    border-radius: var(--r-md);
    border: 1px solid var(--line-strong);
    background: transparent;
    cursor: pointer;
    text-align: left;
    transition: all 0.15s var(--ease);
  }
  .opt:hover {
    background: var(--fill);
  }
  .opt[aria-pressed="true"] {
    border-color: var(--inverse);
    background: var(--fill);
    box-shadow: 0 0 0 1px var(--inverse) inset;
  }
  .opt-title {
    font-weight: 600;
    font-size: 14px;
  }
  .opt-hint {
    font-size: 12px;
    color: var(--text-3);
  }
  .flow {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 18px;
    border-radius: var(--r-lg);
    background: var(--card);
    border: 1px solid var(--line);
  }
  .flow-item {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 13px;
    font-weight: 600;
    white-space: nowrap;
  }
  .flow-line {
    flex: 1;
    height: 1px;
    background: linear-gradient(90deg, var(--line-strong), var(--text-3), var(--line-strong));
  }
  .facts {
    list-style: none;
    padding: 0;
    margin: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
    color: var(--text-2);
  }
  .facts li {
    display: flex;
    gap: 10px;
  }
  .facts :global(svg) {
    color: var(--good-text);
    margin-top: 3px;
    flex: none;
  }
  .tight {
    gap: 0;
    padding: 16px 18px;
  }
  .consent {
    display: flex;
    gap: 12px;
    align-items: flex-start;
    padding: 14px 16px;
    border-radius: var(--r-md);
    border: 1px solid var(--line-strong);
    cursor: pointer;
    color: var(--text-2);
  }
  .consent input {
    margin-top: 3px;
    width: 18px;
    height: 18px;
    accent-color: var(--c-good);
    flex: none;
  }
  .summary {
    display: flex;
    flex-direction: column;
    border-radius: var(--r-lg);
    border: 1px solid var(--line);
    background: var(--card);
  }
  .sum-row {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 14px 18px;
  }
  .sum-row + .sum-row {
    border-top: 1px solid var(--line);
  }
  .sum-ico {
    width: 24px;
    height: 24px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: var(--fill-2);
    color: var(--text-3);
  }
  .sum-ico.ok {
    background: color-mix(in srgb, var(--c-good) 20%, transparent);
    color: var(--good-text);
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    margin-top: 22px;
    padding-top: 22px;
    border-top: 1px solid var(--line);
  }
  @media (max-width: 600px) {
    .cards.three {
      grid-template-columns: 1fr;
    }
    .top {
      margin-bottom: 32px;
    }
    .flow {
      flex-wrap: wrap;
    }
  }
</style>
