import { useEffect, useState, type FormEvent } from 'react'
import { api, ApiError } from '../../lib/api'
import { maskKey, validateKeyValue } from '../../lib/settings/providers'
import { reportError } from '../../lib/store/ui'

/** Stores one secret in the secrets store and never shows it again after it is saved. */
export function SecretField({ secretId, label, hint, onChange }: { secretId: string; label: string; hint?: string; onChange?: (saved: boolean) => void }) {
  const [saved, setSaved] = useState<string | null | undefined>(undefined)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const inputId = `secret-${secretId.replace(/[^a-z0-9]/gi, '-')}`

  useEffect(() => {
    let live = true
    setSaved(undefined)
    void api.secrets.get(secretId).then((value) => { if (live) setSaved(value ? maskKey(value) : null) }, () => { if (live) setSaved(null) })
    return () => { live = false }
  }, [secretId])

  const save = async (event: FormEvent) => {
    event.preventDefault()
    const problem = validateKeyValue(draft)
    if (problem) { setError(problem); return }
    setBusy(true)
    try {
      await api.secrets.put(secretId, draft.trim())
      setSaved(maskKey(draft))
      setDraft('')
      setError(null)
      onChange?.(true)
    } catch (e) {
      if (e instanceof ApiError) setError(e.message)
      else reportError(e)
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    setBusy(true)
    try {
      await api.secrets.remove(secretId)
      setSaved(null)
      onChange?.(false)
    } catch (e) {
      reportError(e)
    } finally {
      setBusy(false)
    }
  }

  if (saved === undefined) return <p className="muted desc">Checking saved key</p>

  if (saved) {
    return (
      <div className="secret-saved">
        <span className="mono muted">{saved}</span>
        <span className="badge" data-state="valid">Saved</span>
        <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void remove()}>Remove</button>
      </div>
    )
  }

  return (
    <form className="secret-form" onSubmit={save} noValidate>
      <label htmlFor={inputId} className="sr-only">{label}</label>
      <input
        id={inputId}
        className="input mono"
        type="password"
        autoComplete="off"
        spellCheck={false}
        data-1p-ignore="true"
        placeholder={label}
        aria-invalid={error ? 'true' : undefined}
        aria-describedby={`${inputId}-msg`}
        value={draft}
        onChange={(e) => { setDraft(e.target.value); setError(null) }}
      />
      <button type="submit" className="btn btn-sm" disabled={busy || !draft.trim()}>Save</button>
      <p id={`${inputId}-msg`} className={error ? 'field-error' : 'field-hint'} role={error ? 'alert' : undefined}>{error ?? hint ?? 'Stored in this browser and never shown again.'}</p>
    </form>
  )
}
