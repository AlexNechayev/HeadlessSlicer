import { mount } from 'svelte'
import { registerSW } from 'virtual:pwa-register'
import App from './App.svelte'
import './app.css'

const app = mount(App, {
  target: document.getElementById('app')!,
})

// Service worker for the offline shell (src/sw.ts). Updates apply on the next load.
registerSW({ immediate: true })

export default app
