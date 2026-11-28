import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { Check, ChevronDown, Loader2, RefreshCw, Search } from 'lucide-react'
import { toast } from 'sonner'
import { fetchProviderModels } from '@/api/config'
import { cn } from '@/lib/utils'

const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e))

function formatSelectedModel(rawId: string, usesCustomBase: boolean): string {
  const id = rawId.trim()
  if (!usesCustomBase) return id
  if (id.startsWith('openai/')) return id
  return `openai/${id}`
}

export default function ModelPickerInput({
  value,
  disabled,
  placeholder = 'gpt-5.4',
  kb,
  apiKey,
  apiBase,
  onChange,
  onCommit,
  onBlur,
  className,
}: {
  value: string
  disabled?: boolean
  placeholder?: string
  kb?: string
  apiKey?: string
  apiBase?: string
  onChange: (next: string) => void
  onCommit?: (next: string) => void
  onBlur?: () => void
  className?: string
}) {
  const { t } = useTranslation('common')
  const [models, setModels] = useState<string[]>([])
  const [usesCustomBase, setUsesCustomBase] = useState(false)
  const [fetching, setFetching] = useState(false)
  const [open, setOpen] = useState(false)
  const [filter, setFilter] = useState('')
  const [menuPos, setMenuPos] = useState<{ top: number; left: number; width: number } | null>(null)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const menuRef = useRef<HTMLDivElement | null>(null)
  const searchInputRef = useRef<HTMLInputElement | null>(null)

  const updateMenuPosition = useCallback(() => {
    const el = rootRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    setMenuPos({
      top: rect.bottom + 6,
      left: rect.left,
      width: rect.width,
    })
  }, [])

  useEffect(() => {
    if (!open) return
    updateMenuPosition()
    const handlePointerDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (
        rootRef.current &&
        !rootRef.current.contains(target) &&
        (!menuRef.current || !menuRef.current.contains(target))
      ) {
        setOpen(false)
      }
    }
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    window.addEventListener('resize', updateMenuPosition)
    window.addEventListener('scroll', updateMenuPosition, true)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
      window.removeEventListener('resize', updateMenuPosition)
      window.removeEventListener('scroll', updateMenuPosition, true)
    }
  }, [open, updateMenuPosition])

  useEffect(() => {
    if (open) {
      const id = window.setTimeout(() => searchInputRef.current?.focus(), 0)
      return () => window.clearTimeout(id)
    }
  }, [open])

  const filteredModels = useMemo(() => {
    const q = filter.trim().toLowerCase()
    if (!q) return models
    return models.filter((m) => m.toLowerCase().includes(q))
  }, [models, filter])

  const handleFetch = async () => {
    if (fetching || disabled) return
    setFetching(true)
    try {
      const payload: { kb?: string; api_key?: string; openai_api_base?: string } = {}
      if (kb) payload.kb = kb
      if (apiKey && apiKey.trim()) payload.api_key = apiKey.trim()
      if (apiBase && apiBase.trim()) payload.openai_api_base = apiBase.trim()
      const res = await fetchProviderModels(payload)
      setModels(res.models)
      setUsesCustomBase(res.uses_custom_base)
      setFilter('')
      if (res.models.length === 0) {
        toast.info(t('modelPicker.emptyToast'))
        setOpen(false)
      } else {
        toast.success(t('modelPicker.fetchedToast', { count: res.models.length }))
        setOpen(true)
      }
    } catch (e) {
      toast.error(t('modelPicker.fetchError', { error: errMsg(e) }))
    } finally {
      setFetching(false)
    }
  }

  const handleSelect = (rawId: string) => {
    const formatted = formatSelectedModel(rawId, usesCustomBase)
    onChange(formatted)
    onCommit?.(formatted)
    setOpen(false)
  }

  const normalizedValue = value.trim()

  return (
    <div ref={rootRef} className={cn('relative mt-1.5', className)}>
      <div className="flex items-center gap-1.5">
        <div className="relative flex-1 min-w-0">
          <input
            value={value}
            disabled={disabled}
            onChange={(e) => onChange(e.target.value)}
            onBlur={onBlur}
            placeholder={placeholder}
            className={cn(
              'w-full h-9 rounded-md border border-input bg-transparent pl-3 text-[13px] font-mono2 outline-none focus-visible:ring-2 focus-visible:ring-ring focus:border-accent-brand',
              models.length > 0 ? 'pr-8' : 'pr-3',
            )}
          />
          {models.length > 0 && (
            <button
              type="button"
              disabled={disabled}
              onClick={() => setOpen((v) => !v)}
              aria-label={t('modelPicker.toggleAria')}
              className="absolute right-1.5 top-1/2 -translate-y-1/2 grid h-6 w-6 place-items-center rounded text-muted-foreground hover:bg-accent hover:text-foreground transition-colors disabled:opacity-50"
            >
              <ChevronDown className={cn('w-3.5 h-3.5 transition-transform', open && 'rotate-180')} />
            </button>
          )}
        </div>
        <button
          type="button"
          onClick={handleFetch}
          disabled={disabled || fetching}
          className="shrink-0 inline-flex items-center gap-1.5 h-9 px-3 rounded-md border border-[hsl(var(--glass-border))] bg-background/60 text-[12px] font-medium text-foreground hover:bg-accent transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {fetching ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
          {fetching ? t('modelPicker.fetching') : t('modelPicker.fetch')}
        </button>
      </div>

      {open &&
        models.length > 0 &&
        menuPos &&
        createPortal(
          <div
            ref={menuRef}
            style={{
              position: 'fixed',
              top: menuPos.top,
              left: menuPos.left,
              width: menuPos.width,
            }}
            className="z-[100] rounded-xl border border-border bg-white dark:bg-zinc-900 text-foreground shadow-xl overflow-hidden"
          >
            <div className="flex items-center gap-2 border-b border-border px-2.5 py-2 bg-white dark:bg-zinc-900">
              <Search className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
              <input
                ref={searchInputRef}
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder={t('modelPicker.searchPlaceholder')}
                className="w-full bg-transparent text-[12.5px] outline-none placeholder:text-muted-foreground"
              />
            </div>
            <div className="max-h-60 overflow-y-auto p-1 bg-white dark:bg-zinc-900">
              {filteredModels.length === 0 ? (
                <div className="px-2.5 py-3 text-center text-[12px] text-muted-foreground">
                  {t('modelPicker.noMatch')}
                </div>
              ) : (
                filteredModels.map((m) => {
                  const formatted = formatSelectedModel(m, usesCustomBase)
                  const selected = normalizedValue === formatted || normalizedValue === m
                  return (
                    <button
                      key={m}
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => handleSelect(m)}
                      className={cn(
                        'w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[12.5px] font-mono2 transition-colors hover:bg-accent',
                        selected && 'bg-accent/70 text-accent-foreground font-medium',
                      )}
                    >
                      <Check className={cn('w-3.5 h-3.5 shrink-0 text-accent-brand', !selected && 'opacity-0')} />
                      <span className="truncate">{m}</span>
                    </button>
                  )
                })
              )}
            </div>
            <div className="border-t border-border px-2.5 py-1.5 text-[11px] text-muted-foreground bg-muted/40">
              {t('modelPicker.countHint', { count: filteredModels.length })}
            </div>
          </div>,
          document.body,
        )}
    </div>
  )
}
