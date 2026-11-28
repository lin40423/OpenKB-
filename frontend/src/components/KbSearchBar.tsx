import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { FileText, Loader2, Search, X } from 'lucide-react'
import { searchKb, type KbSearchHit } from '@/api/wiki'
import { cn } from '@/lib/utils'

const SECTION_BADGE_KEYS: Record<string, string> = {
  concepts: 'overview.concepts.label',
  entities: 'overview.entities.label',
  summaries: 'overview.summaries.label',
  reports: 'overview.reports.label',
}

/**
 * Header-mounted in-KB search input with Ctrl+K shortcut and a Portal results
 * dropdown showing localized titles, section badges, and content snippets.
 */
export default function KbSearchBar({
  kb,
  onSelectHit,
  className,
}: {
  kb: string
  onSelectHit: (hit: KbSearchHit) => void
  className?: string
}) {
  const { t } = useTranslation('kb')
  const [query, setQuery] = useState('')
  const [hits, setHits] = useState<KbSearchHit[]>([])
  const [loading, setLoading] = useState(false)
  const [open, setOpen] = useState(false)
  const [menuPos, setMenuPos] = useState<{ top: number; right: number; width: number } | null>(null)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const menuRef = useRef<HTMLDivElement | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)

  const updatePos = useCallback(() => {
    const el = rootRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const width = Math.min(Math.max(rect.width, 380), window.innerWidth - 32)
    setMenuPos({
      top: rect.bottom + 6,
      right: Math.max(16, window.innerWidth - rect.right),
      width,
    })
  }, [])

  // Reset query when switching KBs.
  useEffect(() => {
    setQuery('')
    setHits([])
    setOpen(false)
  }, [kb])

  // Global Ctrl+K / Cmd+K shortcut to focus KB search.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        inputRef.current?.focus()
        inputRef.current?.select()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    if (!open) return
    updatePos()
    const onMouseDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (
        rootRef.current &&
        !rootRef.current.contains(target) &&
        (!menuRef.current || !menuRef.current.contains(target))
      ) {
        setOpen(false)
      }
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false)
        inputRef.current?.blur()
      }
    }
    document.addEventListener('mousedown', onMouseDown)
    document.addEventListener('keydown', onKeyDown)
    window.addEventListener('resize', updatePos)
    window.addEventListener('scroll', updatePos, true)
    return () => {
      document.removeEventListener('mousedown', onMouseDown)
      document.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('resize', updatePos)
      window.removeEventListener('scroll', updatePos, true)
    }
  }, [open, updatePos])

  useEffect(() => {
    const trimmed = query.trim()
    if (!trimmed) {
      setHits([])
      setLoading(false)
      return
    }
    let cancelled = false
    setLoading(true)
    const timer = window.setTimeout(() => {
      searchKb(kb, trimmed)
        .then((res) => {
          if (!cancelled) {
            setHits(res.hits)
            setOpen(true)
          }
        })
        .catch(() => {
          if (!cancelled) setHits([])
        })
        .finally(() => {
          if (!cancelled) setLoading(false)
        })
    }, 180)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [kb, query])

  const trimmed = query.trim()

  return (
    <div ref={rootRef} className={cn('relative w-56 sm:w-64', className)}>
      <div className="relative flex items-center">
        <Search className="pointer-events-none absolute left-2.5 w-3.5 h-3.5 text-muted-foreground" />
        <input
          ref={inputRef}
          value={query}
          onFocus={() => {
            if (trimmed) setOpen(true)
          }}
          onChange={(e) => {
            setQuery(e.target.value)
            if (e.target.value.trim()) setOpen(true)
          }}
          placeholder={t('search.placeholder')}
          aria-label={t('search.aria')}
          className="w-full h-8 rounded-lg border border-[hsl(var(--glass-border))] bg-background/60 pl-8 pr-7 text-[12.5px] outline-none focus-visible:ring-2 focus-visible:ring-ring focus:border-accent-brand"
        />
        {loading ? (
          <Loader2 className="absolute right-2 w-3.5 h-3.5 animate-spin text-muted-foreground" />
        ) : query ? (
          <button
            type="button"
            onClick={() => {
              setQuery('')
              setHits([])
              setOpen(false)
              inputRef.current?.focus()
            }}
            aria-label={t('search.clearAria')}
            className="absolute right-1.5 grid h-5 w-5 place-items-center rounded text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <X className="w-3 h-3" />
          </button>
        ) : (
          <span className="pointer-events-none absolute right-2 text-[10px] font-mono2 text-muted-foreground/70">
            Ctrl K
          </span>
        )}
      </div>

      {open &&
        trimmed &&
        menuPos &&
        createPortal(
          <div
            ref={menuRef}
            style={{
              position: 'fixed',
              top: menuPos.top,
              right: menuPos.right,
              width: menuPos.width,
            }}
            className="z-[100] rounded-xl border border-border bg-white dark:bg-zinc-900 text-foreground shadow-xl overflow-hidden"
          >
            <div className="max-h-80 overflow-y-auto p-1.5 bg-white dark:bg-zinc-900">
              {loading && hits.length === 0 ? (
                <div className="px-3 py-5 text-center text-[12px] text-muted-foreground">
                  {t('search.searching')}
                </div>
              ) : hits.length === 0 ? (
                <div className="px-3 py-5 text-center text-[12px] text-muted-foreground">
                  {t('search.empty')}
                </div>
              ) : (
                hits.map((hit) => {
                  const badgeKey = SECTION_BADGE_KEYS[hit.section]
                  const badge = badgeKey ? t(badgeKey) : hit.section
                  const showSlug = hit.title !== hit.name
                  return (
                    <button
                      key={hit.path}
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => {
                        onSelectHit(hit)
                        setOpen(false)
                      }}
                      className="w-full text-left rounded-lg px-2.5 py-2 hover:bg-accent transition-colors space-y-0.5"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <FileText className="w-3.5 h-3.5 shrink-0 text-accent-brand" />
                        <span className="text-[13px] font-medium text-foreground truncate">{hit.title}</span>
                        <span className="ml-auto shrink-0 rounded-md bg-muted px-1.5 py-0.5 text-[10.5px] text-muted-foreground">
                          {badge}
                        </span>
                      </div>
                      {showSlug && (
                        <div className="pl-5 text-[11px] font-mono2 text-muted-foreground/75 truncate">
                          {hit.name}
                        </div>
                      )}
                      {hit.snippet && (
                        <p className="pl-5 text-[11.5px] text-muted-foreground line-clamp-2 leading-relaxed">
                          {hit.snippet}
                        </p>
                      )}
                    </button>
                  )
                })
              )}
            </div>
            {hits.length > 0 && (
              <div className="border-t border-border px-3 py-1.5 text-[11px] text-muted-foreground bg-muted/40">
                {t('search.countHint', { count: hits.length })}
              </div>
            )}
          </div>,
          document.body,
        )}
    </div>
  )
}
