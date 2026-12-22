<script lang="ts">
  import ErrorCard from "../lib/components/ErrorCard.svelte";
  import { ApiError, get } from "../lib/api";
  import { app } from "../lib/app.svelte";
  import { addDays, clockTime, dayParam, longDate, n } from "../lib/format";
  import { link, router } from "../lib/router.svelte";
  import type { DayView } from "../lib/types";
  import BackHead from "../lib/components/BackHead.svelte";
  import CourseChart from "../lib/components/CourseChart.svelte";
  import DayNav from "../lib/components/DayNav.svelte";
  import Events from "../lib/components/Events.svelte";
  import Icon from "../lib/components/Icon.svelte";
  import StepBars from "../lib/components/StepBars.svelte";

  const day = $derived(dayParam(router.query, app.today));
  let data = $state<DayView | null>(null);
  let error = $state<string | null>(null);

  $effect(() => {
    void app.dataVersion;
    const wanted = day;
    get<DayView>(`/api/day/${wanted}`)
      .then((d) => {
        if (wanted === day) [data, error] = [d, null];
      })
      .catch((e) => {
        if (wanted === day) error = e instanceof ApiError ? e.message : "Der Tag konnte nicht geladen werden.";
      });
  });

  const q = $derived(router.query.has("day") ? `&day=${day}` : "");
  const latest = $derived(data?.hr_stats?.latest);
  const hasCourse = $derived(!!data && (data.course.hr.length > 0 || data.course.bb.length > 0 || data.course.steps_hourly.some((s) => s !== null)));
</script>

<div class="page narrow">
  <BackHead title="Mein Tag" sub={longDate(new Date(`${day}T12:00:00`))} icon="today" color="var(--text-2)" />
  <DayNav {day} />

  {#if error && data?.date !== day}
    <ErrorCard message={error} />
  {:else if !data || data.date !== day}
    {#each [0, 1, 2] as i (i)}<div class="skeleton sk"></div>{/each}
  {:else}
    {#if !hasCourse}
      <div class="card"><p class="muted small">{day < addDays(app.today, -364) ? "Tagesverläufe gibt es für die letzten 365 Tage." : "Für diesen Tag gibt es noch keinen Verlauf. Neue Werte erscheinen, sobald deine Uhr sie an Garmin Connect übertragen hat; ältere Tage lädt Forma nach und nach."}</p></div>
    {/if}
    <section class="card">
      <a class="head" href={`/metric?m=heart${q}`} {@attach link}>
        <span class="dot" style:background="var(--c-heart)"></span><h2 class="title grow">Herzfrequenz</h2>
        {#if latest}<span class="small muted num">{latest[1]} bpm · {clockTime(latest[0])}</span>{/if}<Icon name="chevronRight" size={15} />
      </a>
      <CourseChart points={data.course.hr} bands={data.bands} color="var(--c-heart)" unit="bpm" ticks={4} label="Herzfrequenz über den Tag" height={150} />
    </section>
    <section class="card">
      <a class="head" href={`/metric?m=battery${q}`} {@attach link}>
        <span class="dot" style:background="var(--c-battery)"></span><h2 class="title grow">Body Battery</h2>
        {#if data.course.bb.length}<span class="small muted num">{data.course.bb.at(-1)?.[1]} / 100 · {clockTime(data.course.bb.at(-1)?.[0] ?? 0)}</span>{/if}<Icon name="chevronRight" size={15} />
      </a>
      <CourseChart points={data.course.bb} bands={data.bands} color="var(--c-battery)" lo={0} hi={100} ticks={2} maxGap={180} label="Body Battery über den Tag" height={120} />
    </section>
    <section class="card">
      <a class="head" href={`/metric?m=steps${q}`} {@attach link}>
        <span class="dot" style:background="var(--c-activity)"></span><h2 class="title grow">Schritte pro Stunde</h2>
        <span class="small muted num">{n(data.summary.steps)}</span><Icon name="chevronRight" size={15} />
      </a>
      <StepBars hours={data.course.steps_hourly} />
    </section>
    <section class="card">
      <h2 class="title ev">Ereignisse{#if data.events.length}<span class="tiny faint">Wirkung auf die Body Battery</span>{/if}</h2>
      <Events events={data.events} bands={data.bands} />
    </section>
  {/if}
</div>

<style>
  .narrow {
    max-width: 820px;
    display: flex;
    flex-direction: column;
    gap: var(--s-4);
  }
  .narrow :global(.back-head) {
    margin-bottom: 0;
  }
  .sk {
    height: 190px;
  }
  .head {
    display: flex;
    align-items: center;
    gap: 9px;
    min-height: 40px;
    margin: -8px 0 4px;
  }
  .head .small {
    white-space: nowrap;
  }
  .ev {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 2px 12px;
    margin-bottom: 4px;
  }
</style>
