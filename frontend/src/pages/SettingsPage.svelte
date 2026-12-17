<script lang="ts">
  import ConnectionSection from '../components/ConnectionSection.svelte'
  import FilamentMappingSection from '../components/FilamentMappingSection.svelte'
  import ProfilesSection from '../components/ProfilesSection.svelte'
  import NotificationsSection from '../components/NotificationsSection.svelte'
  import DiagnosticsSection from '../components/DiagnosticsSection.svelte'
  import Page from '../components/Page.svelte'
</script>

<Page title="Settings">
  <div class="sections">
    <ConnectionSection />
    <ProfilesSection />
    <FilamentMappingSection />
    <NotificationsSection />
    <DiagnosticsSection />
  </div>
</Page>

<style>
  .sections {
    display: flex;
    flex-direction: column;
    gap: 24px;
  }
</style>
