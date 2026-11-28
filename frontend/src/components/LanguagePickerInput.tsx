import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { Check, ChevronDown } from 'lucide-react'
import { UN_LANGUAGES } from '@/lib/languages'
import { cn } from '@/lib/utils'

/**
 * Custom Portal combobox for the wiki output language. Unlike native
 * `<datalist>`, opening the menu always lists every preset language even when
 * a value is already filled, while still allowing free-text custom input.
 */
export default function LanguagePickerInput({
  value,
  disabled,
  placeholder = 'en',
  onChange,
  onCommit,
  onBlur,
  className,
}: {
  value: string
  disabled?: boolean
  placeholder?: string
  onChange: (next: string) => void
  onCommit?: (next: string) => void
  onBlur?: () => void
  className?: string
}) {
  const { t } = useTranslation('common')
  const [open, setOpen] = useState(false)
  const [menuPos, setMenuPos] = useState<{ top: number; left: number; width: number } | null>(null)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const menuRef = useRef<HTMLDivElement | null>(null)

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

  const handleSelect = (langValue: string) => {
    onChange(langValue)
    onCommit?.(langValue)
    setOpen(false)
  }

  const trimmed = value.trim()

  return (
    <div ref={rootRef} className={cn('relative mt-1.5', className)}>
      <div className="relative">
        <input
          value={value}
          disabled={disabled}
          onFocus={() => setOpen(true)}
          onChange={(e) => onChange(e.target.value)}
          onBlur={onBlur}
          placeholder={placeholder}
          className="w-full h-9 rounded-md border border-input bg-transparent pl-3 pr-8 text-[13px] font-mono2 outline-none focus-visible:ring-2 focus-visible:ring-ring focus:border-accent-brand"
        />
        <button
          type="button"
          disabled={disabled}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => setOpen((v) => !v)}
          aria-label={t('languagePicker.toggleAria')}
          className="absolute right-1.5 top-1/2 -translate-y-1/2 grid h-6 w-6 place-items-center rounded text-muted-foreground hover:bg-accent hover:text-foreground transition-colors disabled:opacity-50"
        >
          <ChevronDown className={cn('w-3.5 h-3.5 transition-transform', open && 'rotate-180')} />
        </button>
      </div>

      {open &&
        menuPos &&
        createPortal(
          <div
            ref={menuRef}
            style={{
              position: 'fixed',
              top: menuPos.top,
              left: menuPos.left,
              width: Math.max(menuPos.width, 200),
            }}
            className="z-[100] rounded-xl border border-border bg-white dark:bg-zinc-900 text-foreground shadow-xl overflow-hidden"
          >
            <div className="max-h-60 overflow-y-auto p-1 bg-white dark:bg-zinc-900">
              {UN_LANGUAGES.map((lang) => {
                const selected = trimmed.toLowerCase() === lang.value.toLowerCase()
                return (
                  <button
                    key={lang.value}
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => handleSelect(lang.value)}
                    className={cn(
                      'w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] transition-colors hover:bg-accent',
                      selected && 'bg-accent/70 text-accent-foreground font-medium',
                    )}
                  >
                    <Check className={cn('w-3.5 h-3.5 shrink-0 text-accent-brand', !selected && 'opacity-0')} />
                    <span className="truncate">{lang.label}</span>
                  </button>
                )
              })}
            </div>
            <div className="border-t border-border px-2.5 py-1.5 text-[11px] text-muted-foreground bg-muted/40">
              {t('languagePicker.hint')}
            </div>
          </div>,
          document.body,
        )}
    </div>
  )
}
