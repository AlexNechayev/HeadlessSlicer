import { mount } from 'svelte'
import { registerSW } from 'virtual:pwa-register'
import App from './App.svelte'
import './app.css'
import { resyncSubscription } from './lib/pushApi'

const app = mount(App, {
  target: document.getElementById('app')!,
})

// Service worker for the offline shell (src/sw.ts). Updates apply on the next load.
registerSW({ immediate: true })

export default app

// Re-sync the push subscription with the backend if the endpoint changed.
resyncSubscription((...a) => fetch(...a)).catch(() => {})
