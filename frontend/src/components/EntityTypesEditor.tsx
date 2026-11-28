import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Sparkles, X } from 'lucide-react'

/** The backend's catch-all bucket: it is re-appended server-side on every
 *  write, so the editor renders it as a fixed, non-removable chip. */
const ALWAYS_INCLUDED = 'other'

interface EntityPreset {
  id: 'legalPaper' | 'judgment' | 'monograph' | 'default'
  types: string[]
}

const ENTITY_PRESETS: EntityPreset[] = [
  {
    id: 'legalPaper',
    types: ['scholar', 'theory', 'case', 'statute', 'court', 'concept', 'organization', 'other'],
  },
  {
    id: 'judgment',
    types: ['court', 'case_number', 'party', 'cause_of_action', 'statute', 'dispute_focus', 'holding', 'other'],
  },
  {
    id: 'monograph',
    types: ['author', 'concept', 'framework', 'school_of_thought', 'historical_case', 'work', 'other'],
  },
  {
    id: 'default',
    types: ['person', 'organization', 'product', 'event', 'work', 'place', 'other'],
  },
]

/**
 * Chips editor for the entity-extraction vocabulary, shared by the per-KB
 * override row (KbSettingsSheet) and the global editor (Settings › general).
 * Includes one-click domain presets (legal paper, judgment, monograph, default).
 */
export default function EntityTypesEditor({
  value,
  disabled,
  onChange,
}: {
  /** Current list (server-cleaned effective list, or local draft state). */
  value: string[]
  disabled?: boolean
  /** Receives the complete next list after an add/remove or preset click. */
  onChange: (next: string[]) => void
}) {
  const { t } = useTranslation('common')
  const [draft, setDraft] = useState('')

  const add = () => {
    const seen = new Set(value.map((v) => v.toLowerCase()))
    const added: string[] = []
    for (const part of draft.split(',')) {
      const v = part.trim().toLowerCase()
      if (v === '' || seen.has(v)) continue
      seen.add(v)
      added.push(v)
    }
    setDraft('')
    if (added.length > 0) onChange([...value, ...added])
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground mr-0.5">
          <Sparkles className="w-3 h-3 text-accent-brand" />
          {t('entityTypes.presetsLabel')}
        </span>
        {ENTITY_PRESETS.map((preset) => (
          <button
            key={preset.id}
            type="button"
            disabled={disabled}
            onClick={() => onChange([...preset.types])}
            className="h-6 px-2 rounded-md border border-[hsl(var(--glass-border))] bg-background/60 text-[11px] font-medium text-muted-foreground hover:bg-accent hover:text-foreground transition-colors disabled:opacity-50"
          >
            {t(`entityTypes.presets.${preset.id}`)}
          </button>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-input px-2.5 py-2">
        {value.map((item) => (
          <span
            key={item}
            className="inline-flex items-center gap-1 rounded-full border border-[hsl(var(--glass-border))] bg-muted px-2.5 py-1 text-[11.5px] font-mono2 text-foreground"
          >
            {item}
            {item === ALWAYS_INCLUDED ? (
              <span className="text-[10.5px] text-muted-foreground">{t('entityTypes.always')}</span>
            ) : (
              <button
                type="button"
                onClick={() => onChange(value.filter((x) => x !== item))}
                disabled={disabled}
                aria-label={t('entityTypes.removeAria', { type: item })}
                className="grid h-3.5 w-3.5 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-accent hover:text-foreground disabled:opacity-60"
              >
                <X className="h-2.5 w-2.5" />
              </button>
            )}
          </span>
        ))}
        <input
          value={draft}
          disabled={disabled}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            // Enter confirms IME composition first; only a real Enter adds.
            if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
              e.preventDefault()
              add()
            }
          }}
          placeholder={t('entityTypes.placeholder')}
          aria-label={t('entityTypes.placeholder')}
          className="h-6 min-w-[140px] flex-1 bg-transparent text-[12.5px] font-mono2 outline-none placeholder:text-muted-foreground/70 disabled:opacity-60"
        />
      </div>
    </div>
  )
}
