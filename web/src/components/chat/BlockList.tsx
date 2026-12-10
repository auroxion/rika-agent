import { useState } from 'react'
import type { Block } from '../../lib/api/types'
import { answerBlock, hasSocket } from '../../lib/bridge/blocks'
import { useBlocks } from '../../lib/store/blocks'
import { Icon } from '../common/Icon'

function text(payload: Record<string, unknown>, ...keys: string[]): string {
  for (const key of keys) {
    const value = payload[key]
    if (typeof value === 'string' && value.trim()) return value
  }
  return ''
}

function optionsOf(payload: Record<string, unknown>): Array<{ label: string; value: unknown }> {
  const raw = payload.options
  if (!Array.isArray(raw)) return []
  return raw.map((item) => {
    if (typeof item === 'string') return { label: item, value: item }
    if (item && typeof item === 'object') {
      const record = item as Record<string, unknown>
      const label = text(record, 'label', 'title', 'name') || String(record.value ?? '')
      return { label, value: record.value ?? label }
    }
    return { label: String(item), value: item }
  })
}

function fieldsOf(payload: Record<string, unknown>): Array<{ id: string; label: string }> {
  const raw = payload.fields
  if (!Array.isArray(raw)) return []
  return raw
    .map((item) => {
      if (!item || typeof item !== 'object') return null
      const record = item as Record<string, unknown>
      const id = String(record.id ?? '')
      if (!id) return null
      return { id, label: text(record, 'label', 'title') || id }
    })
    .filter((item): item is { id: string; label: string } => item !== null)
}

function BlockCard({ chatId, block }: { chatId: string; block: Block }) {
  const resolve = useBlocks((s) => s.resolve)
  const [draft, setDraft] = useState('')
  const [form, setForm] = useState<Record<string, string>>({})
  const [sent, setSent] = useState(false)
  const prompt = text(block.payload, 'prompt', 'question', 'label', 'title', 'message')
  const options = optionsOf(block.payload)
  const fields = fieldsOf(block.payload)
  const isProgress = block.type === 'progress'
  const live = hasSocket(chatId)
  // The bridge labels a plan confirmation "Approve plan / Revise"; a plain
  // yes-or-no keeps the generic wording.
  const confirmLabel = text(block.payload, 'confirm_label') || 'Approve'
  const cancelLabel = text(block.payload, 'cancel_label') || 'Dismiss'

  const answer = (value: unknown) => {
    if (!answerBlock(chatId, block.id, value)) return
    setSent(true)
    resolve(chatId, block.id)
  }

  return (
    <section className="block-card" aria-label={isProgress ? 'Progress' : 'Aira needs an answer'}>
      <header className="block-card-head">
        <Icon name={isProgress ? 'clock' : 'alert'} size={15} />
        <span>{isProgress ? 'Working' : 'Needs your answer'}</span>
      </header>
      {prompt && <p className="block-card-prompt">{prompt}</p>}
      {block.type === 'confirm' && (
        <div className="block-card-actions">
          <button type="button" className="btn btn-sm btn-primary" onClick={() => answer(true)} disabled={sent || !live}>
            {confirmLabel}
          </button>
          <button type="button" className="btn btn-sm" onClick={() => answer(false)} disabled={sent || !live}>
            {cancelLabel}
          </button>
        </div>
      )}
      {options.length > 0 && (
        <div className="block-card-actions">
          {options.map((option) => (
            <button
              key={option.label}
              type="button"
              className="btn btn-sm"
              onClick={() => answer(option.value)}
              disabled={sent || !live}
            >
              {option.label}
            </button>
          ))}
        </div>
      )}
      {fields.length > 0 && (
        <form
          className="block-card-form"
          onSubmit={(event) => {
            event.preventDefault()
            answer(form)
          }}
        >
          {fields.map((field) => (
            <div className="field" key={field.id}>
              <label htmlFor={`block-${block.id}-${field.id}`}>{field.label}</label>
              <input
                id={`block-${block.id}-${field.id}`}
                value={form[field.id] ?? ''}
                onChange={(event) => setForm((current) => ({ ...current, [field.id]: event.target.value }))}
              />
            </div>
          ))}
          <button type="submit" className="btn btn-sm btn-primary" disabled={sent || !live}>
            Send
          </button>
        </form>
      )}
      {block.type === 'question' && fields.length === 0 && options.length === 0 && (
        <form
          className="block-card-form"
          onSubmit={(event) => {
            event.preventDefault()
            if (!draft.trim()) return
            answer(draft.trim())
            setDraft('')
          }}
        >
          <div className="field">
            <label htmlFor={`block-${block.id}-answer`}>Your answer</label>
            <input
              id={`block-${block.id}-answer`}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              autoFocus
            />
          </div>
          <button type="submit" className="btn btn-sm btn-primary" disabled={sent || !live || !draft.trim()}>
            Send
          </button>
        </form>
      )}
      {sent && <p className="field-hint">Answer sent. Aira is continuing.</p>}
      {!sent && !live && (
        <p className="field-hint">
          This run is no longer connected. Send the message again to pick the question back up.
        </p>
      )}
    </section>
  )
}

// A stable empty list: a selector that builds a new array on every call makes
// useSyncExternalStore re-render forever (React error #185) on any chat with no
// blocks, which is most of them.
const NO_BLOCKS: Block[] = []

/** Blocks the bridge is waiting on for this chat, newest last. */
export function BlockList({ chatId }: { chatId: string }) {
  const blocks = useBlocks((s) => s.byChat[chatId] ?? NO_BLOCKS)
  if (blocks.length === 0) return null
  return (
    <div className="block-list">
      {blocks.map((block) => (
        <BlockCard key={block.id} chatId={chatId} block={block} />
      ))}
    </div>
  )
}
