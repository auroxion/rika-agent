import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { providerDefs, type ProviderDef, type RemoteModel } from '../../lib/settings/providers'
import { makeRef } from '../../lib/settings/schema'
import { useModels } from '../../lib/store/models'
import { useSettings } from '../../lib/store/settings'
import { Braille, EmptyState } from '../common/States'
import { Icon } from '../common/Icon'
import { Group, ModelSelect, Notice, Panel, Row, formatTokens } from './controls'

const PAGE = 60

function ProviderModels({ def, filter }: { def: ProviderDef; filter: string }) {
  const list = useModels((s) => s.lists[def.id])
  const load = useModels((s) => s.load)
  const enabled = useSettings((s) => s.models.enabled)
  const patch = useSettings((s) => s.patch)
  const [limit, setLimit] = useState(PAGE)

  const chat = useMemo(() => (list?.models ?? []).filter((m) => m.kind === 'chat'), [list?.models])
  const others = (list?.models.length ?? 0) - chat.length
  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase()
    return q ? chat.filter((m) => m.id.toLowerCase().includes(q) || m.label.toLowerCase().includes(q)) : chat
  }, [chat, filter])
  const on = new Set(enabled)
  const enabledHere = chat.filter((m) => on.has(makeRef(def.id, m.id))).length

  const setMany = (models: RemoteModel[], value: boolean) => {
    const refs = new Set(models.map((m) => makeRef(def.id, m.id)))
    const kept = enabled.filter((r) => !refs.has(r))
    patch('models', { enabled: value ? [...kept, ...refs] : kept })
  }
  const toggle = (m: RemoteModel) => setMany([m], !on.has(makeRef(def.id, m.id)))

  return (
    <section className="modelgroup" aria-label={def.name}>
      <header className="modelgroup-head">
        <h3 className="modelgroup-name">{def.name}</h3>
        <span className="muted modelgroup-meta">
          {list?.status === 'ready' ? `${enabledHere} of ${chat.length} on${others ? ` · ${others} other models` : ''}` : ''}
        </span>
        <span className="modelgroup-actions">
          {list?.status === 'ready' && shown.length > 0 && (
            <>
              <button type="button" className="btn btn-sm btn-quiet" onClick={() => setMany(shown, true)}>Turn on shown</button>
              <button type="button" className="btn btn-sm btn-quiet" onClick={() => setMany(shown, false)}>Turn off shown</button>
            </>
          )}
          <button type="button" className="icon-btn" aria-label={`Refresh ${def.name} models`} disabled={list?.status === 'loading'} onClick={() => void load(def.id, true)}>
            <Icon name="refresh" size={16} />
          </button>
        </span>
      </header>
      {list?.status === 'loading' && <p className="muted"><Braille label={`Loading ${def.name} models`} /> Fetching the list from {def.name}</p>}
      {list?.status === 'error' && <Notice tone="warn">{list.error}</Notice>}
      {list?.status === 'ready' && chat.length === 0 && <p className="muted desc">This provider returned no chat models.</p>}
      {list?.status === 'ready' && shown.length === 0 && chat.length > 0 && <p className="muted desc">No models match this search.</p>}
      {shown.length > 0 && (
        <ul className="modellist">
          {shown.slice(0, limit).map((m) => {
            const ref = makeRef(def.id, m.id)
            const id = `m-${def.id}-${m.id}`
            return (
              <li key={m.id} className="modelrow">
                <input id={id} type="checkbox" className="check" checked={on.has(ref)} onChange={() => toggle(m)} />
                <label htmlFor={id} className="modelrow-label">
                  <span className="modelrow-name">{m.label}</span>
                  {m.label !== m.id && <span className="mono muted modelrow-id">{m.id}</span>}
                </label>
                <span className="muted modelrow-meta mono">
                  {[m.contextWindow ? formatTokens(m.contextWindow) : '', m.vision ? 'vision' : ''].filter(Boolean).join(' · ')}
                </span>
              </li>
            )
          })}
        </ul>
      )}
      {shown.length > limit && (
        <button type="button" className="btn btn-sm" onClick={() => setLimit((n) => n + PAGE)}>Show {Math.min(PAGE, shown.length - limit)} more</button>
      )}
    </section>
  )
}

export function ModelsSection() {
  const customProviders = useSettings((s) => s.customProviders)
  const providers = useSettings((s) => s.providers)
  const defaultModel = useSettings((s) => s.models.defaultModel)
  const enabled = useSettings((s) => s.models.enabled)
  const patch = useSettings((s) => s.patch)
  const loadAll = useModels((s) => s.loadAll)
  const lists = useModels((s) => s.lists)
  const [filter, setFilter] = useState('')

  const active = providerDefs(customProviders).filter((d) => (providers[d.id]?.keys.length ?? 0) > 0)

  useEffect(() => { void loadAll() }, [loadAll, active.length])

  const loading = active.some((d) => lists[d.id]?.status === 'loading')

  return (
    <Panel title="Models" intro="Models come from your providers. Turn on the ones you want in the model switcher and pick a default.">
      {active.length === 0 ? (
        <EmptyState
          icon="key"
          title="No providers connected"
          body="Add an API key and the models your account can use appear here."
          action={<Link to="/settings/providers" className="btn btn-primary">Add a key</Link>}
        />
      ) : (
        <>
          <Group title="Default">
            <Row title="Default model" hint="Used for new chats. Only models you turned on are listed." htmlFor="default-model">
              <ModelSelect id="default-model" label="Default model" value={defaultModel} filter={{ kinds: ['chat'], enabledOnly: true }} noneLabel="First available" onChange={(v) => patch('models', { defaultModel: v })} />
            </Row>
            <p className="field-hint">{enabled.length} {enabled.length === 1 ? 'model' : 'models'} in the switcher.</p>
          </Group>
          <Group
            title="Available models"
            action={
              <button type="button" className="btn btn-sm" disabled={loading} onClick={() => void loadAll(true)}>
                <Icon name="refresh" size={14} /> {loading ? 'Refreshing' : 'Refresh all'}
              </button>
            }
          >
            <div className="field">
              <label htmlFor="model-filter">Filter</label>
              <input id="model-filter" className="input" type="search" placeholder="Search by name or id" value={filter} onChange={(e) => setFilter(e.target.value)} />
            </div>
            {active.map((def) => <ProviderModels key={def.id} def={def} filter={filter} />)}
          </Group>
        </>
      )}
    </Panel>
  )
}
