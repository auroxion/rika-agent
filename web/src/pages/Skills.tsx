import { useEffect, useRef, useState } from 'react'
import { ConfirmDialog } from '../components/common/ConfirmDialog'
import { EmptyState, ErrorState, SkeletonRows } from '../components/common/States'
import { Icon } from '../components/common/Icon'
import { TopBar } from '../components/shell/TopBar'
import { ApiError } from '../lib/api'
import type { Skill, SkillFormat } from '../lib/api/types'
import { useLenis } from '../lib/hooks/useLenis'
import { useSkills } from '../lib/store/skills'
import { reportError, useUi } from '../lib/store/ui'

const FORMATS: Array<{ value: SkillFormat; label: string; hint: string }> = [
  { value: 'default', label: 'Default', hint: 'Lead paragraph, key points, example code when asked.' },
  { value: 'bullets', label: 'Bullets', hint: 'At most five short points.' },
  { value: 'table', label: 'Table', hint: 'Two options side by side.' },
  { value: 'steps', label: 'Steps', hint: 'A numbered procedure.' },
  { value: 'review', label: 'Code review', hint: 'Static checks on attached files.' },
]

interface FormState {
  name: string
  trigger: string
  description: string
  prompt: string
  format: SkillFormat
}

const BLANK: FormState = { name: '', trigger: '', description: '', prompt: '', format: 'default' }

function SkillForm({ initial, editing, onClose }: { initial: FormState; editing: Skill | null; onClose: () => void }) {
  const add = useSkills((s) => s.add)
  const update = useSkills((s) => s.update)
  const toast = useUi((s) => s.toast)
  const [form, setForm] = useState(initial)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [saving, setSaving] = useState(false)
  const set = <K extends keyof FormState>(key: K, value: FormState[K]) => setForm((f) => ({ ...f, [key]: value }))

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    setErrors({})
    try {
      if (editing) await update(editing.id, form)
      else await add(form)
      toast(editing ? 'Skill updated.' : 'Skill added.')
      onClose()
    } catch (err) {
      if (err instanceof ApiError && err.fields) setErrors(err.fields)
      else reportError(err)
    } finally {
      setSaving(false)
    }
  }

  const err = (key: string) => (errors[key] ? <p id={`skill-${key}-error`} className="field-error">{errors[key]}</p> : null)
  const aria = (key: string) => ({ 'aria-invalid': Boolean(errors[key]), 'aria-describedby': errors[key] ? `skill-${key}-error` : undefined })

  return (
    <form className="inline-form skill-form" onSubmit={submit} noValidate aria-label={editing ? `Edit ${editing.name}` : 'New skill'}>
      <div className="form-grid">
        <div className="field">
          <label htmlFor="skill-name">Name</label>
          <input id="skill-name" className="input" value={form.name} maxLength={40} autoFocus onChange={(e) => set('name', e.target.value)} {...aria('name')} />
          {err('name')}
        </div>
        <div className="field">
          <label htmlFor="skill-trigger">Trigger</label>
          <div className="input-prefix">
            <span className="mono" aria-hidden="true">@</span>
            <input id="skill-trigger" className="input mono" value={form.trigger.replace(/^@/, '')} maxLength={24} autoCapitalize="none" spellCheck={false} onChange={(e) => set('trigger', e.target.value.toLowerCase())} {...aria('trigger')} />
          </div>
          <p className="field-hint">Type this after @ in the composer.</p>
          {err('trigger')}
        </div>
      </div>
      <div className="field">
        <label htmlFor="skill-description">Description</label>
        <input id="skill-description" className="input" value={form.description} maxLength={120} onChange={(e) => set('description', e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="skill-prompt">Prompt</label>
        <textarea id="skill-prompt" className="textarea" value={form.prompt} maxLength={2000} onChange={(e) => set('prompt', e.target.value)} {...aria('prompt')} />
        <p className="field-hint">Stored with the skill and sent to your backend. The local simulator uses the output shape below instead.</p>
        {err('prompt')}
      </div>
      <div className="field">
        <label htmlFor="skill-format">Output shape</label>
        <select id="skill-format" className="select" value={form.format} onChange={(e) => set('format', e.target.value as SkillFormat)}>
          {FORMATS.map((f) => <option key={f.value} value={f.value}>{f.label}</option>)}
        </select>
        <p className="field-hint">{FORMATS.find((f) => f.value === form.format)?.hint}</p>
      </div>
      <div className="form-actions">
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="submit" className="btn btn-primary" disabled={saving}>{saving ? 'Saving' : editing ? 'Save changes' : 'Add skill'}</button>
      </div>
    </form>
  )
}

export function SkillsPage() {
  const skills = useSkills((s) => s.skills)
  const status = useSkills((s) => s.status)
  const error = useSkills((s) => s.error)
  const load = useSkills((s) => s.load)
  const toggle = useSkills((s) => s.toggle)
  const remove = useSkills((s) => s.remove)
  const [form, setForm] = useState<{ initial: FormState; editing: Skill | null } | null>(null)
  const [doomed, setDoomed] = useState<Skill | null>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  useLenis(scroll, inner)
  useEffect(() => void load(), [load])

  return (
    <div className="page">
      <TopBar title={<h1 className="page-title">Skills</h1>}>
        {!form && <button type="button" className="btn btn-primary btn-sm" onClick={() => setForm({ initial: BLANK, editing: null })}><Icon name="plus" size={16} /> Add skill</button>}
      </TopBar>
      <div className="page-scroll" ref={scroll}>
        <div className="page-col" ref={inner}>
          <p className="page-lede desc">Skills shape how a reply is written. Type <span className="mono">@trigger</span> in the composer to apply one, in chats and in Telegram bots.</p>

          {form && <SkillForm key={form.editing?.id ?? 'new'} initial={form.initial} editing={form.editing} onClose={() => setForm(null)} />}

          {status === 'loading' && <SkeletonRows rows={4} widths={['100%']} />}
          {status === 'error' && <ErrorState message={error ?? 'Could not load skills.'} onRetry={() => void load(true)} />}
          {status === 'ready' && skills.length === 0 && <EmptyState icon="bolt" title="No skills yet" body="Add one to reuse a prompt and output shape." />}

          {skills.length > 0 && (
            <ul className="rows">
              {skills.map((s) => (
                <li key={s.id} className="skill-row" data-enabled={s.enabled}>
                  <div className="row-main">
                    <p className="row-title">{s.name} <span className="mono muted skill-trigger">@{s.trigger}</span></p>
                    <p className="row-sub muted desc">{s.description || 'No description.'}</p>
                    <p className="row-sub muted">{s.source === 'built-in' ? 'Built in' : 'Custom'} · {FORMATS.find((f) => f.value === s.format)?.label} output</p>
                  </div>
                  <div className="row-actions">
                    {s.source === 'custom' && (
                      <>
                        <button type="button" className="icon-btn" aria-label={`Edit ${s.name}`} onClick={() => setForm({ editing: s, initial: { name: s.name, trigger: s.trigger, description: s.description, prompt: s.prompt, format: s.format } })}><Icon name="edit" size={16} /></button>
                        <button type="button" className="icon-btn" aria-label={`Delete ${s.name}`} onClick={() => setDoomed(s)}><Icon name="trash" size={16} /></button>
                      </>
                    )}
                    <span className="switch-hit">
                      <button type="button" role="switch" aria-checked={s.enabled} aria-label={`${s.enabled ? 'Disable' : 'Enable'} ${s.name}`} className="switch" onClick={() => void toggle(s.id, !s.enabled)} />
                    </span>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
      <ConfirmDialog
        open={doomed !== null}
        title="Delete this skill?"
        body={`"${doomed?.name ?? ''}" will be removed. Chatbots that use it keep working without it.`}
        confirmLabel="Delete skill"
        onCancel={() => setDoomed(null)}
        onConfirm={async () => {
          const target = doomed
          setDoomed(null)
          if (target) try { await remove(target.id) } catch (err) { reportError(err) }
        }}
      />
    </div>
  )
}
