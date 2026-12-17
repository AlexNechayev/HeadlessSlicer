/**
 * The current uploaded job, shared between the Import tab and the New Print Job sheet (HS-27).
 * HS-27: read `jobStore.current` ({ job_id, files, ignored }) and call `jobStore.clear()` when done.
 */
import type { UploadResult } from './importApi'

class JobStore {
  current = $state<UploadResult | null>(null)

  set(result: UploadResult) {
    this.current = result
  }

  clear() {
    this.current = null
  }
}

export const jobStore = new JobStore()
export type { JobStore }
