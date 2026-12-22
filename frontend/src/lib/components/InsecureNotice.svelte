<script lang="ts">
  import Icon from "./Icon.svelte";

  // False over plain HTTP (except localhost): entries are then readable on the network.
  const insecure = !window.isSecureContext;
</script>

{#if insecure}
  <div class="insecure" role="note">
    <Icon name="info" size={16} />
    <p class="small">Diese Verbindung ist nicht verschlüsselt (HTTP). Passwort und Schlüssel sind im Netzwerk mitlesbar. Nutze nur ein vertrauenswürdiges Heimnetz, besser HTTPS über einen Reverse-Proxy oder ein VPN.</p>
  </div>
{/if}

<style>
  .insecure {
    display: flex;
    gap: 10px;
    padding: 12px 14px;
    border: 1px solid var(--c-fair);
    border-radius: 12px;
    color: var(--text-2);
  }
  .insecure :global(svg) {
    flex: none;
    margin-top: 2px;
    color: var(--fair-text);
  }
  .insecure p {
    margin: 0;
  }
</style>
