import { svelte } from '@sveltejs/vite-plugin-svelte'
import { svelteTesting } from '@testing-library/svelte/vite'
import { VitePWA } from 'vite-plugin-pwa'
import { defineConfig } from 'vitest/config'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    svelte(),
    svelteTesting(),
    VitePWA({
      // Our own service worker (src/sw.ts), so later tasks can add push handlers.
      strategies: 'injectManifest',
      srcDir: 'src',
      filename: 'sw.ts',
      registerType: 'autoUpdate',
      // Registered from src/main.ts via `virtual:pwa-register`.
      injectRegister: false,
      injectManifest: {
        // Manifest icons and the manifest itself are added by the plugin.
        globPatterns: ['**/*.{js,css,html,svg}'],
      },
      manifest: {
        id: '/',
        name: 'HeadlessSlicer',
        short_name: 'Slicer',
        description: 'Slice and print 3D models on your Klipper printer from your phone.',
        start_url: '/',
        scope: '/',
        display: 'standalone',
        orientation: 'portrait',
        theme_color: '#f26b1d',
        background_color: '#f2f2f7',
        icons: [
          { src: '/pwa-192x192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
          { src: '/pwa-512x512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
          {
            src: '/maskable-icon-512x512.png',
            sizes: '512x512',
            type: 'image/png',
            purpose: 'maskable',
          },
          {
            src: '/apple-touch-icon-180x180.png',
            sizes: '180x180',
            type: 'image/png',
            purpose: 'any',
          },
        ],
      },
    }),
  ],
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/setupTests.ts'],
    include: ['src/**/*.test.ts'],
  },
})
