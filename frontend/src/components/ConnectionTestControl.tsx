import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AlertTriangle, CheckCircle2, Loader2, PlugZap, Wand2, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { testProviderConnection, type TestConnectionResponse } from '@/api/config'

const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e))

export default function ConnectionTestControl({
  kb,
  model,
  apiKey,
  apiBase,
  disabled,
  onApplyFix,
}: {
  kb?: string
  model?: string
  apiKey?: string
  apiBase?: string
  disabled?: boolean
  onApplyFix?: (fix: { apiBase?: string; model?: string }) => void
}) {
  const { t } = useTranslation('common')
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<TestConnectionResponse | null>(null)

  const handleTest = async () => {
    if (testing || disabled) return
    setTesting(true)
    setResult(null)
    try {
      const payload: { kb?: string; model?: string; api_key?: string; openai_api_base?: string } = {}
      if (kb) payload.kb = kb
      if (model && model.trim()) payload.model = model.trim()
      if (apiKey && apiKey.trim()) payload.api_key = apiKey.trim()
      if (apiBase && apiBase.trim()) payload.openai_api_base = apiBase.trim()
      const res = await testProviderConnection(payload)
      setResult(res)
      if (res.ok) {
        toast.success(t('connTest.success', { ms: res.latency_ms ?? 0 }))
      }
    } catch (e) {
      const msg = errMsg(e)
      setResult({ ok: false, message: msg })
      toast.error(t('connTest.failed', { error: msg }))
    } finally {
      setTesting(false)
    }
  }

  const hasFix = Boolean(result && !result.ok && (result.suggested_api_base || result.suggested_model))

  return (
    <div className="space-y-2">
      <button
        type="button"
        onClick={handleTest}
        disabled={disabled || testing}
        className="inline-flex items-center gap-1.5 h-9 px-3.5 rounded-xl border border-[hsl(var(--glass-border))] bg-background/60 text-[12.5px] font-medium text-foreground hover:bg-accent transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
      >
        {testing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <PlugZap className="w-3.5 h-3.5 text-accent-brand" />}
        {testing ? t('connTest.testing') : t('connTest.button')}
      </button>

      {result && result.ok && (
        <div className="flex items-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-[12px] text-emerald-700 dark:text-emerald-400">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{t('connTest.success', { ms: result.latency_ms ?? 0 })}</span>
        </div>
      )}

      {result && !result.ok && hasFix && (
        <div className="rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-2.5 text-[12px] text-amber-800 dark:text-amber-300 space-y-2">
          <div className="flex items-start gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
            <div className="min-w-0 space-y-1">
              <div className="font-medium">{t('connTest.fixSuggest')}</div>
              {result.suggested_api_base && (
                <div className="font-mono2 text-[11.5px] break-all">
                  API Base URL → {result.suggested_api_base}
                </div>
              )}
              {result.suggested_model && (
                <div className="font-mono2 text-[11.5px] break-all">
                  Model → {result.suggested_model}
                </div>
              )}
            </div>
          </div>
          {onApplyFix && (
            <button
              type="button"
              onClick={() => {
                onApplyFix({
                  apiBase: result.suggested_api_base ?? undefined,
                  model: result.suggested_model ?? undefined,
                })
                setResult(null)
                toast.success(t('connTest.fixApplied'))
              }}
              className="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-lg bg-amber-600 text-white text-[11.5px] font-medium hover:bg-amber-600/90 transition-colors"
            >
              <Wand2 className="w-3 h-3" />
              {t('connTest.applyFix')}
            </button>
          )}
        </div>
      )}

      {result && !result.ok && !hasFix && (
        <div className="flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-[12px] text-red-600 dark:text-red-400">
          <XCircle className="w-4 h-4 shrink-0 mt-0.5" />
          <span className="break-all">{t('connTest.failed', { error: result.message })}</span>
        </div>
      )}
    </div>
  )
}
