import { useState } from 'react'
import { newId } from '../../lib/id'
import { DEFAULT_SYSTEM_PROMPT } from '../../lib/settings/schema'
import { useSettings } from '../../lib/store/settings'
import { ConfirmDialog } from '../common/ConfirmDialog'
import { Icon } from '../common/Icon'
import { Group, Notice, Panel } from './controls'

const MAX_PROMPTS = 30
const MAX_LENGTH = 12000

export function PromptsSection() {
  const { items, defaultId } = useSettings((s) => s.prompts)
  const patch = useSettings((s) => s.patch)
  const [selectedId, setSelectedId] = useState<string>(defaultId ?? items[0]?.id ?? '')
  const [confirm, setConfirm] = useState(false)
  const selected = items.find((p) => p.id === selectedId) ?? items[0]

  const update = (id: string, change: { name?: string; content?: string }) =>
    patch('prompts', { items: items.map((p) => (p.id === id ? { ...p, ...change } : p)) })

  const add = () => {
    if (items.length >= MAX_PROMPTS) return
    const id = newId('prompt')
    patch('prompts', { items: [...items, { id, name: `Prompt ${items.length + 1}`, content: DEFAULT_SYSTEM_PROMPT }] })
    setSelectedId(id)
  }

  const remove = (id: string) => {
    const rest = items.filter((p) => p.id !== id)
    patch('prompts', { items: rest, defaultId: defaultId === id ? (rest[0]?.id ?? null) : defaultId })
    setSelectedId(rest[0]?.id ?? '')
  }

  return (
    <Panel title="System prompts" intro="Instructions sent ahead of every conversation. Keep several and choose which one new chats start with.">
      <div className="split">
        <Group
          title="Your prompts"
          action={<button type="button" className="btn btn-sm" disabled={items.length >= MAX_PROMPTS} onClick={add}><Icon name="plus" size={14} /> New</button>}
        >
          <ul className="picklist" aria-label="System prompts">
            {items.map((p) => (
              <li key={p.id}>
                <button type="button" className="pick" aria-current={p.id === selected?.id ? 'true' : undefined} onClick={() => setSelectedId(p.id)}>
                  <span className="pick-name">{p.name || 'Untitled'}</span>
                  {p.id === defaultId && <span className="badge" data-state="valid">Default</span>}
                </button>
              </li>
            ))}
          </ul>
        </Group>

        {selected && (
          <Group title="Edit prompt">
            <div className="field">
              <label htmlFor="prompt-name">Name</label>
              <input id="prompt-name" className="input" maxLength={60} value={selected.name} onChange={(e) => update(selected.id, { name: e.target.value })} />
            </div>
            <div className="field">
              <label htmlFor="prompt-content">Instructions</label>
              <textarea id="prompt-content" className="textarea mono prompt-area" rows={10} maxLength={MAX_LENGTH} value={selected.content} onChange={(e) => update(selected.id, { content: e.target.value })} />
              <p className="field-hint">{selected.content.length.toLocaleString()} of {MAX_LENGTH.toLocaleString()} characters</p>
            </div>
            {selected.content.trim() === '' && <Notice tone="warn">An empty prompt sends no instructions at all.</Notice>}
            <div className="actions">
              <button type="button" className="btn" disabled={selected.id === defaultId} onClick={() => patch('prompts', { defaultId: selected.id })}>
                {selected.id === defaultId ? 'This is the default' : 'Use for new chats'}
              </button>
              <button type="button" className="btn btn-danger" disabled={items.length <= 1} onClick={() => setConfirm(true)}><Icon name="trash" size={16} /> Delete</button>
            </div>
          </Group>
        )}
      </div>
      <ConfirmDialog
        open={confirm}
        title={`Delete ${selected?.name ?? 'this prompt'}?`}
        body="Chats that already started keep working. This prompt is removed from the list."
        confirmLabel="Delete prompt"
        onCancel={() => setConfirm(false)}
        onConfirm={() => { setConfirm(false); if (selected) remove(selected.id) }}
      />
    </Panel>
  )
}
