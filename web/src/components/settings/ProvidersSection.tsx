import { useState, type FormEvent } from 'react'
import { ApiError } from '../../lib/api'
import { providerDefs, ProviderError, type ProviderDef } from '../../lib/settings/providers'
import { useModels } from '../../lib/store/models'
import { useProviders } from '../../lib/store/providers'
import { useSettings } from '../../lib/store/settings'
import { reportError, useUi } from '../../lib/store/ui'
import { ConfirmDialog } from '../common/ConfirmDialog'
import { Icon } from '../common/Icon'
import { Group, Notice, Panel } from './controls'

const NO_KEYS: readonly never[] = []

function fieldErrors(error: unknown): Record<string, string> | null {
  return error instanceof ApiError && error.fields ? error.fields : null
}

function KeyRow({ def, keyId }: { def: ProviderDef; keyId: string }) {
  const key = useSettings((s) => s.providers[def.id]?.keys.find((k) => k.id === keyId))
  const { testKey, removeKey, renameKey } = useProviders()
  const toast = useUi((s) => s.toast)
  const [testing, setTesting] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  if (!key) return null

  const test = async () => {
    setTesting(true)
    try {
      const count = await testKey(def.id, key.id)
      toast(`${key.label} works. ${count} ${count === 1 ? 'model' : 'models'} available.`)
    } catch (error) {
      if (error instanceof ProviderError) toast(`${key.label}: ${error.message}`, 'error')
      else reportError(error)
    } finally {
      setTesting(false)
    }
  }

  const commit = () => {
    setEditing(false)
    if (draft.trim() && draft.trim() !== key.label) renameKey(def.id, key.id, draft)
  }

  return (
    <li className="keyrow">
      <span className="keyrow-main">
        {editing ? (
          <input
            className="input keyrow-edit"
            autoFocus
            aria-label="Key name"
            maxLength={60}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => { if (e.key === 'Enter') commit(); if (e.key === 'Escape') setEditing(false) }}
          />
        ) : (
          <button type="button" className="keyrow-name" onClick={() => { setDraft(key.label); setEditing(true) }} title="Rename">{key.label}</button>
        )}
        <span className="mono muted keyrow-mask">{key.masked}</span>
      </span>
      <span className="badge" data-state={key.status}>
        {key.status === 'valid' ? 'Working' : key.status === 'invalid' ? 'Rejected' : 'Not checked'}
      </span>
      <span className="keyrow-actions">
        <button type="button" className="btn btn-sm" disabled={testing} onClick={test}>{testing ? 'Testing' : 'Test'}</button>
        <button type="button" className="icon-btn" aria-label={`Remove ${key.label}`} onClick={() => setConfirm(true)}><Icon name="trash" size={16} /></button>
      </span>
      <ConfirmDialog
        open={confirm}
        title={`Remove ${key.label}?`}
        body="The key is deleted from this browser. It is not revoked at the provider."
        confirmLabel="Remove key"
        onCancel={() => setConfirm(false)}
        onConfirm={() => { setConfirm(false); void removeKey(def.id, key.id).catch(reportError) }}
      />
    </li>
  )
}

function AddKeyForm({ def }: { def: ProviderDef }) {
  const addKey = useProviders((s) => s.addKey)
  const [label, setLabel] = useState('')
  const [value, setValue] = useState('')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setErrors({})
    try {
      await addKey(def.id, label, value)
      setLabel('')
      setValue('')
    } catch (error) {
      const fields = fieldErrors(error)
      if (fields) setErrors(fields)
      else reportError(error)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="keyform" onSubmit={submit} noValidate>
      <div className="field">
        <label htmlFor={`label-${def.id}`}>Name</label>
        <input id={`label-${def.id}`} className="input" maxLength={60} placeholder="Personal, Work, Backup" autoComplete="off" value={label} onChange={(e) => setLabel(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor={`key-${def.id}`}>API key{def.keyOptional ? ' (optional)' : ''}</label>
        <input
          id={`key-${def.id}`}
          className="input mono"
          type="password"
          autoComplete="off"
          spellCheck={false}
          data-1p-ignore="true"
          aria-invalid={errors.key ? 'true' : undefined}
          aria-describedby={`key-hint-${def.id}`}
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
        {errors.key ? <p id={`key-hint-${def.id}`} className="field-error" role="alert">{errors.key}</p> : <p id={`key-hint-${def.id}`} className="field-hint">{def.keyHint}</p>}
      </div>
      <button type="submit" className="btn btn-primary" disabled={busy || !value.trim()}><Icon name="plus" size={16} /> Add key</button>
    </form>
  )
}

function BaseUrlField({ def }: { def: ProviderDef }) {
  const setBaseUrl = useProviders((s) => s.setBaseUrl)
  const configured = useSettings((s) => (def.custom ? '' : (s.providers[def.id]?.baseUrl ?? '')))
  const [draft, setDraft] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const shown = draft ?? (configured || def.baseUrl)
  const commit = () => {
    if (draft === null) return
    try {
      setBaseUrl(def.id, draft)
      setError(null)
      setDraft(null)
    } catch (e) {
      setError(fieldErrors(e)?.baseUrl ?? 'This address is not valid.')
    }
  }
  return (
    <div className="field">
      <label htmlFor={`base-${def.id}`}>Endpoint</label>
      <input
        id={`base-${def.id}`}
        className="input mono"
        spellCheck={false}
        value={shown}
        aria-invalid={error ? 'true' : undefined}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => { if (e.key === 'Enter') commit() }}
      />
      {error ? <p className="field-error" role="alert">{error}</p> : <p className="field-hint">Keys are only sent to this address, and only over https or to localhost.</p>}
    </div>
  )
}

function ProviderCard({ def }: { def: ProviderDef }) {
  const [open, setOpen] = useState(false)
  const keys = useSettings((s) => s.providers[def.id]?.keys ?? NO_KEYS)
  const list = useModels((s) => s.lists[def.id])
  const removeCustom = useProviders((s) => s.removeCustom)
  const [confirm, setConfirm] = useState(false)
  const panelId = `provider-${def.id}`
  const summary = keys.length === 0
    ? def.keyOptional ? 'No key needed' : 'No keys'
    : `${keys.length} ${keys.length === 1 ? 'key' : 'keys'}`

  return (
    <li className="provider" data-open={open}>
      <button type="button" className="provider-head" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen((v) => !v)}>
        <span className="provider-name">{def.name}</span>
        <span className="muted provider-meta">
          {summary}
          {list?.status === 'ready' && ` · ${list.models.length} models`}
          {list?.status === 'error' && ' · could not load models'}
        </span>
        <Icon name="chevronDown" size={16} className="provider-chevron" />
      </button>
      {open && (
        <div id={panelId} className="provider-body">
          {keys.length > 0 && (
            <>
              <ul className="keylist" aria-label={`${def.name} keys`}>
                {keys.map((k) => <KeyRow key={k.id} def={def} keyId={k.id} />)}
              </ul>
              {keys.length > 1 && <p className="field-hint">Keys are tried in this order. If one is rejected or rate limited, the next one is used.</p>}
            </>
          )}
          {list?.status === 'error' && <Notice tone="warn">{list.error}</Notice>}
          <AddKeyForm def={def} />
          <BaseUrlField def={def} />
          <div className="provider-foot">
            {def.docsUrl && <a className="link" href={def.docsUrl} target="_blank" rel="noopener noreferrer">Where to get a key <Icon name="external" size={13} /></a>}
            {def.custom && <button type="button" className="btn btn-sm btn-danger" onClick={() => setConfirm(true)}><Icon name="trash" size={14} /> Remove provider</button>}
          </div>
        </div>
      )}
      <ConfirmDialog
        open={confirm}
        title={`Remove ${def.name}?`}
        body="Its keys are deleted from this browser and any model choices that use it are cleared."
        confirmLabel="Remove provider"
        onCancel={() => setConfirm(false)}
        onConfirm={() => { setConfirm(false); void removeCustom(def.id).catch(reportError) }}
      />
    </li>
  )
}

function AddCustom() {
  const addCustom = useProviders((s) => s.addCustom)
  const [name, setName] = useState('')
  const [url, setUrl] = useState('')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const submit = (event: FormEvent) => {
    event.preventDefault()
    try {
      addCustom(name, url)
      setName('')
      setUrl('')
      setErrors({})
    } catch (error) {
      setErrors(fieldErrors(error) ?? { name: 'This provider could not be added.' })
    }
  }
  return (
    <form className="keyform keyform-inline" onSubmit={submit} noValidate>
      <div className="field">
        <label htmlFor="custom-name">Name</label>
        <input id="custom-name" className="input" maxLength={40} value={name} aria-invalid={errors.name ? 'true' : undefined} onChange={(e) => setName(e.target.value)} />
        {errors.name && <p className="field-error" role="alert">{errors.name}</p>}
      </div>
      <div className="field">
        <label htmlFor="custom-url">Base URL</label>
        <input id="custom-url" className="input mono" spellCheck={false} placeholder="https://llm.internal.example.com/v1" value={url} aria-invalid={errors.baseUrl ? 'true' : undefined} onChange={(e) => setUrl(e.target.value)} />
        {errors.baseUrl && <p className="field-error" role="alert">{errors.baseUrl}</p>}
      </div>
      <button type="submit" className="btn" disabled={!name.trim() || !url.trim()}><Icon name="plus" size={16} /> Add provider</button>
    </form>
  )
}

export function ProvidersSection() {
  const custom = useSettings((s) => s.customProviders)
  const defs = providerDefs(custom)
  return (
    <Panel title="Providers" intro="Add API keys for the services you use. You can add several keys to one provider and Aira falls back from one to the next.">
      <Notice>Keys are stored in this browser only, in IndexedDB, and are sent only to the provider they belong to. Backups never include them. Anyone with access to this browser profile can read them, so use keys with spending limits.</Notice>
      <Group title="Services">
        <ul className="providers">
          {defs.map((def) => <ProviderCard key={def.id} def={def} />)}
        </ul>
      </Group>
      <Group title="Custom provider" hint="Any server that implements the OpenAI compatible /models endpoint, such as LM Studio, vLLM or a company gateway.">
        <AddCustom />
      </Group>
    </Panel>
  )
}
