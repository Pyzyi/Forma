<script lang="ts">
  import { get } from "../api";
  import { duration, km, n, pace, tsDate, tsTime } from "../format";
  import { MUSCLES, labelOf } from "../labels";
  import type { SessionDetail } from "../types";
  import Modal from "./Modal.svelte";
  import SourceBadge from "./SourceBadge.svelte";
  import Spinner from "./Spinner.svelte";

  let { id = $bindable(null) }: { id: string | null } = $props();
  let open = $state(false);
  let detail = $state<SessionDetail | null>(null);
  let error = $state<string | null>(null);

  $effect(() => {
    if (!id) return;
    open = true;
    detail = null;
    error = null;
    const current = id;
    get<SessionDetail>(`/api/training/sessions/${encodeURIComponent(current)}`)
      .then((d) => {
        if (id === current) detail = d;
      })
      .catch(() => (error = "Einheit konnte nicht geladen werden."));
  });
  $effect(() => {
    if (!open) id = null;
  });

  const SET_LABEL: Record<string, string> = { warmup: "W", dropset: "D", failure: "F" };
</script>

<Modal bind:open title={detail?.title ?? "Einheit"} wide>
  {#if error}
    <p class="error-text">{error}</p>
  {:else if !detail}
    <div class="loading"><Spinner size={22} /></div>
  {:else}
    <div class="head-meta">
      <span class="muted small">{tsDate(detail.start_ts)} · {tsTime(detail.start_ts)}</span>
      {#each detail.sources as s (s)}<SourceBadge source={s} />{/each}
    </div>
    <div class="kpis">
      <div><span class="eyebrow">Dauer</span><span class="kv num">{duration(detail.duration_s)}</span></div>
      {#if detail.tonnage_kg !== undefined}<div><span class="eyebrow">Volumen</span><span class="kv num">{n(detail.tonnage_kg)} kg</span></div>{/if}
      {#if detail.work_sets !== undefined}<div><span class="eyebrow">Arbeitssätze</span><span class="kv num">{detail.work_sets}</span></div>{/if}
      {#if detail.distance_m}<div><span class="eyebrow">Distanz</span><span class="kv num">{km(detail.distance_m)}</span></div>{/if}
      {#if detail.avg_speed_mps && detail.activity_type?.includes("run")}<div><span class="eyebrow">Pace</span><span class="kv num">{pace(detail.avg_speed_mps)}</span></div>{/if}
      <div><span class="eyebrow">Ø / Max HF</span><span class="kv num">{detail.avg_hr ?? "–"} / {detail.max_hr ?? "–"}</span></div>
      <div><span class="eyebrow">Kalorien</span><span class="kv num">{n(detail.calories)}</span></div>
      <div><span class="eyebrow">Training Load</span><span class="kv num">{n(detail.training_load)}</span></div>
      {#if detail.aerobic_te}<div><span class="eyebrow">Trainingseffekt</span><span class="kv num">{n(detail.aerobic_te, 1)} / {n(detail.anaerobic_te, 1)}</span></div>{/if}
    </div>

    {#if detail.exercises?.length}
      <div class="exercises">
        {#each detail.exercises as ex, i (i)}
          <div class="ex">
            <div class="ex-head">
              <span class="ex-title">{ex.title}</span>
              {#if ex.muscle}<span class="pill">{labelOf(MUSCLES, ex.muscle)}</span>{/if}
              <span class="grow"></span>
              {#if ex.best_e1rm}<span class="small muted num">e1RM {n(ex.best_e1rm, 1)} kg</span>{/if}
            </div>
            <table>
              <thead><tr><th>Satz</th><th>Gewicht</th><th>Wdh.</th><th>RPE</th></tr></thead>
              <tbody>
                {#each ex.sets as s, j (j)}
                  <tr class={{ warm: s.type === "warmup" }}>
                    <td><span class="set-badge">{SET_LABEL[s.type ?? ""] ?? j + 1 - ex.sets.slice(0, j).filter((x) => x.type === "warmup").length}</span></td>
                    <td class="num">{s.weight_kg !== undefined ? `${n(s.weight_kg, s.weight_kg % 1 ? 1 : 0)} kg` : s.duration_s ? duration(s.duration_s) : "–"}</td>
                    <td class="num">{s.reps ?? (s.distance_m ? `${s.distance_m} m` : "–")}</td>
                    <td class="num">{s.rpe !== undefined && s.rpe !== null ? n(s.rpe, s.rpe % 1 ? 1 : 0) : "–"}</td>
                  </tr>
                {/each}
              </tbody>
            </table>
          </div>
        {/each}
      </div>
    {/if}
  {/if}
</Modal>

<style>
  .loading {
    display: grid;
    place-items: center;
    height: 200px;
  }
  .head-meta {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 18px;
  }
  .kpis {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(130px, 1fr));
    gap: 1px;
    background: var(--line);
    border: 1px solid var(--line);
    border-radius: var(--r-md);
    overflow: hidden;
  }
  .kpis > div {
    background: var(--card);
    padding: 12px 14px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .kv {
    font-size: 17px;
    font-weight: 650;
  }
  .exercises {
    margin-top: 20px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .ex {
    border: 1px solid var(--line);
    border-radius: var(--r-md);
    padding: 14px 16px;
  }
  .ex-head {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 8px;
  }
  .ex-title {
    font-weight: 600;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13.5px;
  }
  th {
    text-align: left;
    font-weight: 550;
    color: var(--text-3);
    font-size: 11.5px;
    padding: 4px 0;
  }
  td {
    padding: 6px 0;
    border-top: 1px solid var(--line);
  }
  tr.warm td {
    color: var(--text-3);
  }
  .set-badge {
    display: inline-grid;
    place-items: center;
    width: 22px;
    height: 22px;
    border-radius: 6px;
    background: var(--fill);
    font-size: 11.5px;
    font-weight: 600;
  }
</style>
