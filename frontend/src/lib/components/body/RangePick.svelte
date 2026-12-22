<script lang="ts">
  import { ALL } from "../../body";
  import Segmented from "../Segmented.svelte";
  let { range = $bindable() }: { range: number } = $props();
</script>

<Segmented
  label="Zeitraum"
  bind:value={range}
  options={[
    { value: 90, label: "90 T" },
    { value: 180, label: "6 M" },
    { value: 365, label: "1 J" },
    { value: ALL, label: "Alles" },
  ]}
/>
