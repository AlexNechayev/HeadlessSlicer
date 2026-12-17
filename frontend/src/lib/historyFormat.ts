import type { HistoryStatus } from './historyApi'

export function statusLabel(s: HistoryStatus): string {
  switch (s) {
    case 'completed':
      return 'Completed'
    case 'cancelled':
      return 'Cancelled'
    case 'error':
      return 'Failed'
    case 'in_progress':
      return 'In progress'
    default:
      return 'Interrupted'
  }
}

/** `start_time` is Unix seconds. */
export function formatDate(unix: number): string {
  return new Date(unix * 1000).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}
