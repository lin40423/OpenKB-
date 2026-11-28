import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Circle,
  Loader2,
  OctagonX,
  X,
  XCircle,
  AlertTriangle,
} from 'lucide-react'
import { toast } from 'sonner'
import { cancelJob, dismissJob, listJobs, type CompileJob, type JobStep } from '@/api/jobs'
import { cn } from '@/lib/utils'

const STAGES: Array<CompileJob['stage']> = ['prepare', 'summary', 'plan', 'generate', 'finalize']

function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  const m = Math.floor(s / 60)
  const r = s % 60
  return m > 0 ? `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}` : `${r}s`
}

function formatTokens(n: number): string {
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`
  return String(n)
}

function formatStepLabel(step: JobStep, t: TFunction<'common'>): string {
  const raw = step.label
  const low = raw.toLowerCase()
  if (low === 'summary') return t('compileProgress.stepNames.summary')
  if (low === 'concepts-plan') return t('compileProgress.stepNames.plan')
  if (low === 'summary-rewrite') return t('compileProgress.stepNames.rewrite')
  if (low.startsWith('file:')) return t('compileProgress.stepNames.file', { name: raw.slice(5).trim() })
  if (low.startsWith('concept:')) return t('compileProgress.stepNames.concept', { name: raw.slice(8).trim() })
  if (low.startsWith('entity-update:')) return t('compileProgress.stepNames.merge', { name: raw.slice(14).trim() })
  if (low.startsWith('update:')) return t('compileProgress.stepNames.merge', { name: raw.slice(7).trim() })
  if (low.startsWith('entity:')) return t('compileProgress.stepNames.entity', { name: raw.slice(7).trim() })
  if (low.startsWith('tree:')) return t('compileProgress.stepNames.tree', { name: raw.slice(5).trim() })
  return raw
}

/**
 * Global bottom-right floating compile progress widget. Survives route changes
 * and full page reloads by polling `/api/v1/jobs`, ticks live per-second
 * heartbeats, supports cancelling active runs, and triggers KB inventory
 * refresh when a job finishes.
 */
export default function CompileProgressWidget() {
  const { t } = useTranslation('common')
  const [jobs, setJobs] = useState<CompileJob[]>([])
  const [expanded, setExpanded] = useState(true)
  const [nowSec, setNowSec] = useState(() => Date.now() / 1000)
  const [clockOffset, setClockOffset] = useState(0)
  const [cancellingId, setCancellingId] = useState<string | null>(null)
  const prevStatusRef = useRef<Record<string, string>>({})

  const pollOnce = useCallback(async () => {
    try {
      const snap = await listJobs()
      setClockOffset(snap.server_time - Date.now() / 1000)
      setJobs(snap.jobs)

      // Detect active -> terminal transitions to refresh KB lists automatically.
      const prev = prevStatusRef.current
      let finishedAny = false
      for (const j of snap.jobs) {
        const oldStatus = prev[j.job_id]
        if (
          (oldStatus === 'running' || oldStatus === 'cancelling') &&
          (j.status === 'completed' || j.status === 'failed' || j.status === 'cancelled')
        ) {
          finishedAny = true
        }
      }
      const nextMap: Record<string, string> = {}
      for (const j of snap.jobs) nextMap[j.job_id] = j.status
      prevStatusRef.current = nextMap

      if (finishedAny) {
        window.dispatchEvent(new CustomEvent('openkb:reload-kbs'))
        window.dispatchEvent(new CustomEvent('openkb:job-finished'))
      }
    } catch {
      // Server may be restarting or auth-gated; ignore transient poll errors.
    }
  }, [])

  const hasActive = useMemo(
    () => jobs.some((j) => j.status === 'running' || j.status === 'cancelling'),
    [jobs],
  )

  useEffect(() => {
    void pollOnce()
    const interval = window.setInterval(() => {
      void pollOnce()
    }, hasActive ? 1500 : 4500)
    return () => window.clearInterval(interval)
  }, [pollOnce, hasActive])

  // Live 1-second heartbeat tick while any job is running.
  useEffect(() => {
    if (!hasActive) return
    const timer = window.setInterval(() => setNowSec(Date.now() / 1000), 1000)
    return () => window.clearInterval(timer)
  }, [hasActive])

  // Listen for upload starts from KbDetail to poll immediately without waiting 4.5s.
  useEffect(() => {
    const onKick = () => {
      setExpanded(true)
      void pollOnce()
    }
    window.addEventListener('openkb:upload-started', onKick)
    return () => window.removeEventListener('openkb:upload-started', onKick)
  }, [pollOnce])

  const primary = useMemo(() => {
    const active = jobs.find((j) => j.status === 'running' || j.status === 'cancelling')
    return active ?? jobs[0] ?? null
  }, [jobs])

  if (!primary) return null

  const serverNow = nowSec + clockOffset
  const isActive = primary.status === 'running' || primary.status === 'cancelling'
  const totalElapsed = Math.max(
    0,
    (primary.finished_at ?? serverNow) - primary.started_at,
  )
  const runningStep = [...primary.steps].reverse().find((s) => s.status === 'running') ?? null
  const runningStepElapsed = runningStep ? Math.max(0, serverNow - runningStep.started_at) : 0
  const isSlowStep = isActive && runningStepElapsed >= 45

  const stageIdx = primary.stage === 'done' ? STAGES.length : STAGES.indexOf(primary.stage)

  const handleCancel = async () => {
    if (cancellingId === primary.job_id) return
    setCancellingId(primary.job_id)
    try {
      const updated = await cancelJob(primary.job_id)
      setJobs((prev) => prev.map((j) => (j.job_id === updated.job_id ? updated : j)))
      toast.info(t('compileProgress.cancelRequested'))
    } catch {
      toast.error(t('compileProgress.cancelError'))
    } finally {
      setCancellingId(null)
    }
  }

  const handleDismiss = async () => {
    try {
      await dismissJob(primary.job_id)
      setJobs((prev) => prev.filter((j) => j.job_id !== primary.job_id))
    } catch {
      setJobs((prev) => prev.filter((j) => j.job_id !== primary.job_id))
    }
  }

  return (
    <div className="fixed bottom-4 right-4 z-[60] w-[400px] max-w-[calc(100vw-2rem)] rounded-2xl border border-border bg-white/95 dark:bg-zinc-900/95 backdrop-blur-md shadow-2xl overflow-hidden text-foreground">
      {/* Header row */}
      <div className="px-3.5 py-2.5 flex items-center gap-2 border-b border-border/70">
        {isActive ? (
          <Loader2 className="w-4 h-4 shrink-0 animate-spin text-accent-brand" />
        ) : primary.status === 'completed' ? (
          <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-500" />
        ) : primary.status === 'cancelled' ? (
          <OctagonX className="w-4 h-4 shrink-0 text-amber-500" />
        ) : (
          <XCircle className="w-4 h-4 shrink-0 text-red-500" />
        )}

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 text-[12.5px] font-semibold truncate">
            <span className="truncate">
              {primary.status === 'cancelling'
                ? t('compileProgress.statusCancelling')
                : primary.status === 'running'
                  ? t('compileProgress.statusRunning', { kb: primary.kb })
                  : primary.status === 'completed'
                    ? t('compileProgress.statusCompleted', { kb: primary.kb })
                    : primary.status === 'cancelled'
                      ? t('compileProgress.statusCancelled', { kb: primary.kb })
                      : t('compileProgress.statusFailed', { kb: primary.kb })}
            </span>
            {primary.total_files > 1 && (
              <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 text-[10.5px] font-mono2 text-muted-foreground">
                {Math.min(primary.completed_files + (isActive ? 1 : 0), primary.total_files)}/{primary.total_files}
              </span>
            )}
          </div>
          <div className="text-[11px] text-muted-foreground truncate">
            {primary.current_file || primary.kb} · {t('compileProgress.elapsed', { time: formatDuration(totalElapsed) })}
          </div>
        </div>

        <span className="shrink-0 text-[12px] font-mono2 font-semibold tabular-nums text-accent-brand">
          {primary.percent}%
        </span>

        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-label={t('compileProgress.toggleAria')}
          className="grid h-6 w-6 shrink-0 place-items-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground transition-colors"
        >
          {expanded ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronUp className="w-3.5 h-3.5" />}
        </button>

        {!isActive && (
          <button
            type="button"
            onClick={handleDismiss}
            aria-label={t('actions.close')}
            className="grid h-6 w-6 shrink-0 place-items-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground transition-colors"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        )}
      </div>

      {/* Progress bar */}
      <div className="px-3.5 pt-2.5 pb-2 space-y-2">
        <div className="h-2 w-full rounded-full bg-muted overflow-hidden">
          <div
            style={{ width: `${primary.percent}%` }}
            className={cn(
              'h-full rounded-full transition-all duration-500 ease-out',
              primary.status === 'completed'
                ? 'bg-emerald-500'
                : primary.status === 'failed'
                  ? 'bg-red-500'
                  : primary.status === 'cancelled'
                    ? 'bg-amber-500'
                    : 'bg-accent-brand',
            )}
          />
        </div>

        {/* Live active step summary + Cancel button */}
        <div className="flex items-center gap-2 text-[11.5px]">
          <div className="min-w-0 flex-1 truncate text-muted-foreground">
            {isActive && runningStep ? (
              <span>
                {formatStepLabel(runningStep, t)} ·{' '}
                <span className="font-mono2 tabular-nums text-foreground">
                  {formatDuration(runningStepElapsed)}
                </span>
              </span>
            ) : isActive && primary.total_items > 0 ? (
              <span>
                {t('compileProgress.itemsCount', {
                  done: primary.completed_items,
                  total: primary.total_items,
                })}
              </span>
            ) : primary.status === 'completed' ? (
              <span>
                {t('compileProgress.doneSummary', {
                  added: primary.added_count,
                  skipped: primary.skipped_count,
                })}
                {primary.total_out_tokens > 0
                  ? ` · ${formatTokens(primary.total_in_tokens + primary.total_out_tokens)} tok`
                  : ''}
              </span>
            ) : (
              <span>{primary.message || primary.status}</span>
            )}
          </div>

          {isActive && (
            <button
              type="button"
              disabled={primary.cancel_requested || cancellingId === primary.job_id}
              onClick={handleCancel}
              className="shrink-0 inline-flex items-center gap-1 h-6 px-2 rounded-md border border-red-500/30 bg-red-500/10 text-[11px] font-medium text-red-600 dark:text-red-400 hover:bg-red-500/20 transition-colors disabled:opacity-50"
            >
              <OctagonX className="w-3 h-3" />
              {primary.cancel_requested ? t('compileProgress.cancellingBtn') : t('compileProgress.cancelBtn')}
            </button>
          )}
        </div>

        {isSlowStep && (
          <div className="flex items-center gap-1.5 rounded-lg bg-amber-500/10 border border-amber-500/25 px-2.5 py-1.5 text-[11px] text-amber-700 dark:text-amber-300">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            <span>{t('compileProgress.slowHint')}</span>
          </div>
        )}
      </div>

      {/* Expanded 5-stage stepper + live step timeline */}
      {expanded && (
        <div className="border-t border-border/70 px-3.5 py-2.5 space-y-2.5 bg-muted/20">
          {/* 5-stage stepper */}
          <div className="flex items-center justify-between gap-1 text-[10.5px]">
            {STAGES.map((st, i) => {
              const done = stageIdx > i || primary.status === 'completed'
              const current = stageIdx === i && isActive
              return (
                <div
                  key={st}
                  className={cn(
                    'flex-1 text-center rounded-md py-1 px-1 font-medium truncate',
                    done
                      ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-400'
                      : current
                        ? 'bg-accent-brand/15 text-accent-brand'
                        : 'bg-muted/60 text-muted-foreground',
                  )}
                >
                  {t(`compileProgress.stages.${st}`)}
                </div>
              )
            })}
          </div>

          {primary.total_items > 0 && (
            <div className="flex items-center justify-between text-[11px] text-muted-foreground">
              <span>
                {t('compileProgress.itemsCount', {
                  done: primary.completed_items,
                  total: primary.total_items,
                })}
              </span>
              {primary.total_in_tokens + primary.total_out_tokens > 0 && (
                <span className="font-mono2 tabular-nums">
                  {formatTokens(primary.total_in_tokens + primary.total_out_tokens)} tokens
                </span>
              )}
            </div>
          )}

          {/* Scrollable step log */}
          <div className="max-h-44 overflow-y-auto space-y-1 pr-0.5">
            {primary.steps.map((step) => {
              const stepSec =
                step.elapsed_s != null
                  ? step.elapsed_s
                  : step.status === 'running'
                    ? Math.max(0, serverNow - step.started_at)
                    : 0
              return (
                <div
                  key={step.id}
                  className="flex items-center gap-2 text-[11.5px] py-0.5"
                >
                  {step.status === 'running' ? (
                    <Loader2 className="w-3 h-3 shrink-0 animate-spin text-accent-brand" />
                  ) : step.status === 'done' ? (
                    <CheckCircle2 className="w-3 h-3 shrink-0 text-emerald-500" />
                  ) : step.status === 'cancelled' ? (
                    <OctagonX className="w-3 h-3 shrink-0 text-amber-500" />
                  ) : step.status === 'error' ? (
                    <XCircle className="w-3 h-3 shrink-0 text-red-500" />
                  ) : (
                    <Circle className="w-3 h-3 shrink-0 text-muted-foreground/50" />
                  )}
                  <span className="min-w-0 flex-1 truncate text-foreground/90">
                    {formatStepLabel(step, t)}
                  </span>
                  <span className="shrink-0 font-mono2 text-[10.5px] tabular-nums text-muted-foreground">
                    {stepSec > 0 ? `${stepSec.toFixed(1)}s` : ''}
                    {step.out_tokens > 0 ? ` · ${formatTokens(step.out_tokens)}t` : ''}
                  </span>
                </div>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}
