import { apiFetch } from "./client"

export interface JobStep {
  id: string
  label: string
  kind: string
  status: "running" | "done" | "error" | "cancelled"
  started_at: number
  finished_at: number | null
  elapsed_s: number | null
  in_tokens: number
  out_tokens: number
}

export interface CompileJob {
  job_id: string
  kb: string
  status: "running" | "cancelling" | "completed" | "failed" | "cancelled"
  total_files: number
  completed_files: number
  current_file_index: number
  current_file: string
  stage: "prepare" | "summary" | "plan" | "generate" | "finalize" | "done"
  percent: number
  total_items: number
  completed_items: number
  steps: JobStep[]
  total_in_tokens: number
  total_out_tokens: number
  started_at: number
  finished_at: number | null
  cancel_requested: boolean
  dismissed: boolean
  message: string
  added_count: number
  skipped_count: number
  failed_count: number
}

export interface JobsSnapshot {
  server_time: number
  jobs: CompileJob[]
}

export function listJobs(): Promise<JobsSnapshot> {
  return apiFetch<JobsSnapshot>("/api/v1/jobs")
}

export function cancelJob(jobId: string): Promise<CompileJob> {
  return apiFetch<CompileJob>(`/api/v1/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" })
}

export function dismissJob(jobId: string): Promise<{ ok: boolean; job_id: string }> {
  return apiFetch<{ ok: boolean; job_id: string }>(`/api/v1/jobs/${encodeURIComponent(jobId)}/dismiss`, {
    method: "POST",
  })
}
