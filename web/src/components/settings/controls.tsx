import { useId, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useModelOptions } from '../../lib/hooks/useModelOptions'
import { describeRef, type ModelOption, type OptionFilter } from '../../lib/store/models'
import { useSettings } from '../../lib/store/settings'
import type { ModelRef } from '../../lib/settings/schema'
import { Icon } from '../common/Icon'

export function Panel({ title, intro, children }: { title: string; intro?: string; children: ReactNode }) {
  return (
    <div className="spanel">
      <header className="spanel-head">
        <h2 className="spanel-title">{title}</h2>
        {intro && <p className="desc spanel-intro">{intro}</p>}
      </header>
      <div className="spanel-body">{children}</div>
    </div>
  )
}

export function Group({ title, hint, children, action }: { title?: string; hint?: string; children: ReactNode; action?: ReactNode }) {
  return (
    <section className="sgroup">
      {(title || action) && (
        <div className="sgroup-head">
          <div>
            {title && <h3 className="sgroup-title">{title}</h3>}
            {hint && <p className="desc sgroup-hint">{hint}</p>}
          </div>
          {action}
        </div>
      )}
      <div className="sgroup-body">{children}</div>
    </section>
  )
}

export function Row({ title, hint, children, stacked, htmlFor, disabled }: {
  title: string; hint?: string; children: ReactNode; stacked?: boolean; htmlFor?: string; disabled?: boolean
}) {
  return (
    <div className="setting-row" data-stacked={stacked ? 'true' : undefined} data-disabled={disabled ? 'true' : undefined}>
      <div className="setting-text">
        {htmlFor ? <label htmlFor={htmlFor} className="setting-title">{title}</label> : <p className="setting-title">{title}</p>}
        {hint && <p className="setting-hint desc">{hint}</p>}
      </div>
      <div className="setting-control">{children}</div>
    </div>
  )
}

export function Notice({ children, tone = 'info' }: { children: ReactNode; tone?: 'info' | 'warn' }) {
  return (
    <p className="snotice" data-tone={tone} role="note">
      <Icon name="alert" size={16} />
      <span>{children}</span>
    </p>
  )
}

export function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <span className="switch-hit">
      <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} className="switch" onClick={() => onChange(!checked)} />
    </span>
  )
}

export function Segmented<T extends string>({ value, options, onChange, label, disabled }: {
  value: T; options: ReadonlyArray<{ value: T; label: string }>; onChange: (v: T) => void; label: string; disabled?: boolean
}) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" disabled={disabled} aria-pressed={value === o.value} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  )
}

export function Select<T extends string>({ value, options, onChange, label, id, disabled }: {
  value: T; options: ReadonlyArray<{ value: T; label: string }>; onChange: (v: T) => void; label: string; id?: string; disabled?: boolean
}) {
  return (
    <select id={id} className="select" aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value as T)}>
      {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  )
}

export function Slider({ value, min, max, step, onChange, label, format, disabled }: {
  value: number; min: number; max: number; step: number; onChange: (v: number) => void; label: string; format?: (v: number) => string; disabled?: boolean
}) {
  const id = useId()
  const fill = max === min ? 0 : ((value - min) / (max - min)) * 100
  return (
    <div className="slider">
      <input
        id={id}
        type="range"
        className="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        aria-label={label}
        style={{ ['--fill' as string]: `${fill}%` }}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      <output htmlFor={id} className="mono slider-value">{format ? format(value) : value}</output>
    </div>
  )
}

/** A number field that keeps its own text while typing and commits a clamped value on blur. */
export function NumberField({ value, min, max, onChange, label, nullable, placeholder, step = 1, suffix, disabled }: {
  value: number | null; min: number; max: number; onChange: (v: number | null) => void; label: string
  nullable?: boolean; placeholder?: string; step?: number; suffix?: string; disabled?: boolean
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const shown = draft ?? (value === null ? '' : String(value))
  const commit = () => {
    if (draft === null) return
    const text = draft.trim()
    setDraft(null)
    if (text === '') { if (nullable) onChange(null); return }
    const parsed = Number(text)
    if (Number.isFinite(parsed)) onChange(Math.min(max, Math.max(min, parsed)))
  }
  return (
    <span className="numfield">
      <input
        className="input mono"
        inputMode="decimal"
        aria-label={label}
        placeholder={placeholder}
        value={shown}
        step={step}
        disabled={disabled}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => { if (e.key === 'Enter') commit() }}
      />
      {suffix && <span className="muted numfield-suffix">{suffix}</span>}
    </span>
  )
}

export function ModelSelect({ value, onChange, label, id, noneLabel, filter, disabled }: {
  value: ModelRef | null; onChange: (v: ModelRef | null) => void; label: string; id?: string
  noneLabel?: string; filter?: OptionFilter; disabled?: boolean
}) {
  const options = useModelOptions(filter)
  const customProviders = useSettings((s) => s.customProviders)
  const known = value === null || options.some((o) => o.ref === value)
  const groups = new Map<string, ModelOption[]>()
  for (const o of options) groups.set(o.providerName, [...(groups.get(o.providerName) ?? []), o])
  const empty = options.length === 0 && value === null
  return (
    <div className="modelselect">
      <select
        id={id}
        className="select"
        aria-label={label}
        disabled={disabled || (empty && !noneLabel)}
        value={value ?? ''}
        onChange={(e) => onChange(e.target.value === '' ? null : e.target.value)}
      >
        {noneLabel !== undefined && <option value="">{noneLabel}</option>}
        {noneLabel === undefined && value === null && <option value="">{empty ? 'No models available' : 'Choose a model'}</option>}
        {!known && value && <option value={value}>Unavailable: {describeRef(value, customProviders)}</option>}
        {[...groups.entries()].map(([name, items]) => (
          <optgroup key={name} label={name}>
            {items.map((o) => <option key={o.ref} value={o.ref}>{o.label}</option>)}
          </optgroup>
        ))}
      </select>
      {empty && <Link to="/settings/providers" className="modelselect-link">Add a provider key</Link>}
    </div>
  )
}

/** Free-form list of short tokens with add and remove. */
export function TokenList({ values, onChange, label, max, maxLength, pattern, patternHint, placeholder }: {
  values: string[]; onChange: (v: string[]) => void; label: string; max: number; maxLength: number
  pattern?: RegExp; patternHint?: string; placeholder?: string
}) {
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)
  const add = () => {
    const text = draft.trim()
    if (!text) return
    if (text.length > maxLength) { setError(`Use ${maxLength} characters or fewer.`); return }
    if (pattern && !pattern.test(text)) { setError(patternHint ?? 'This value is not valid.'); return }
    if (values.includes(text)) { setError('This value is already in the list.'); return }
    if (values.length >= max) { setError(`You can add up to ${max}.`); return }
    onChange([...values, text])
    setDraft('')
    setError(null)
  }
  return (
    <div className="tokenlist">
      {values.length > 0 && (
        <ul className="chips" aria-label={label}>
          {values.map((v) => (
            <li key={v} className="chip mono">
              <span>{v}</span>
              <button type="button" className="chip-x" aria-label={`Remove ${v}`} onClick={() => onChange(values.filter((x) => x !== v))}><Icon name="close" size={12} /></button>
            </li>
          ))}
        </ul>
      )}
      <div className="tokenlist-add">
        <input
          className="input mono"
          aria-label={`Add to ${label}`}
          placeholder={placeholder}
          value={draft}
          aria-invalid={error ? 'true' : undefined}
          onChange={(e) => { setDraft(e.target.value); setError(null) }}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add() } }}
        />
        <button type="button" className="btn btn-sm" onClick={add}>Add</button>
      </div>
      {error && <p className="field-error" role="alert">{error}</p>}
    </div>
  )
}

export function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${+(n / 1_000_000).toFixed(1)}M`
  if (n >= 1000) return `${+(n / 1000).toFixed(n % 1000 === 0 ? 0 : 1)}K`
  return String(n)
}
