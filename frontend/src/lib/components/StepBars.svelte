<script lang="ts">
  import Chart from "./Chart.svelte";

  let { hours, height = 120 }: { hours: (number | null)[]; height?: number } = $props();
  const labels = Array.from({ length: 24 }, (_, i) => String(i));
</script>

<Chart values={hours} {labels} color="var(--c-activity)" kind="bar" {height} zeroBased highlightLast={false} labelFormat={(h) => `${h.padStart(2, "0")}:00`} />
