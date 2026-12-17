<script lang="ts">
  import ConnectionSection from '../components/ConnectionSection.svelte'
  import Page from '../components/Page.svelte'
</script>

<Page title="Settings">
  <div class="sections">
    <ConnectionSection />
    <!-- Later: profiles, notifications, Spoolman, diagnostics. -->
  </div>
</Page>

<style>
  .sections {
    display: flex;
    flex-direction: column;
    gap: 24px;
  }
</style>
