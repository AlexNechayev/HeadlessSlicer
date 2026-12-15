import type { Component } from 'svelte'
import HistoryPage from './pages/HistoryPage.svelte'
import ImportPage from './pages/ImportPage.svelte'
import PrinterPage from './pages/PrinterPage.svelte'
import SettingsPage from './pages/SettingsPage.svelte'

export interface Tab {
  /** Hash path: `#/<path>`. */
  path: string
  /** Visible label and accessible name. */
  label: string
  /** SVG path data for a 24x24 stroked icon. */
  icon: string
  component: Component
}

/** Bottom tab bar, in display order. The first tab is the default route. */
export const tabs: readonly Tab[] = [
  {
    path: 'import',
    label: 'Import',
    // Tray with an arrow coming in.
    icon: 'M12 3.5v11M7.5 10l4.5 4.5 4.5-4.5M4 14.5V19a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 19v-4.5',
    component: ImportPage,
  },
  {
    path: 'printer',
    label: 'Printer',
    icon: 'M5 21V4h14v17M3 21h18M9.5 7h5v3h-5ZM12 10v2M7.5 17.5h9M10 17.5V15h4v2.5',
    component: PrinterPage,
  },
  {
    path: 'history',
    label: 'History',
    icon: 'M3.5 12a8.5 8.5 0 1 0 2.5-6M3.5 4v4h4M12 7.5V12l3 2',
    component: HistoryPage,
  },
  {
    path: 'settings',
    label: 'Settings',
    icon: 'M4 6h9M17 6h3M15 4v4M4 12h3M11 12h9M9 10v4M4 18h11M19 18h1M17 16v4',
    component: SettingsPage,
  },
]

export const defaultTab = tabs[0]
