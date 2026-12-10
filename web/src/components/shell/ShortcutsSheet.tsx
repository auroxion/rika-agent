import { useEffect, useRef } from 'react'
import { useUi } from '../../lib/store/ui'

/**
 * What the keys actually do. Every row here is wired somewhere in the app; a
 * shortcut that only exists in this list would be a lie, so adding one means
 * wiring it first.
 */
const GROUPS: { title: string; rows: [string, string][] }[] = [
  {
    title: 'Everywhere',
    rows: [
      ['⌘K / Ctrl K', 'Command palette'],
      ['?', 'This list (or an empty composer)'],
      ['⌘/ / Ctrl /', 'This list, from anywhere'],
      ['⌘N / Ctrl N', 'New chat'],
      ['Esc', 'Close a menu or dialog'],
    ],
  },
  {
    title: 'Composer',
    rows: [
      ['Enter', 'Send'],
      ['Shift Enter', 'New line'],
      ['⌘Enter / Ctrl Enter', 'Send'],
      ['/', 'Slash commands'],
      ['@', 'Skills for this chat'],
    ],
  },
  {
    title: 'Lists and palettes',
    rows: [
      ['↑ ↓', 'Move the selection'],
      ['Enter', 'Take the selection'],
      ['Tab', 'Complete the command'],
    ],
  },
]

export function ShortcutsSheet() {
  const open = useUi((s) => s.shortcutsOpen)
  const setOpen = useUi((s) => s.setShortcutsOpen)
  const close = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (open) close.current?.focus()
  }, [open])

  if (!open) return null
  return (
    <div className="modal-backdrop" role="presentation" onClick={() => setOpen(false)}>
      <div
        className="modal sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby="shortcuts-title"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="sheet-head">
          <h2 id="shortcuts-title" className="confirm-title">Keyboard shortcuts</h2>
          <button ref={close} type="button" className="icon-btn" aria-label="Close shortcuts" onClick={() => setOpen(false)}>
            ✕
          </button>
        </header>
        <div className="sheet-body">
          {GROUPS.map((group) => (
            <section key={group.title} className="sheet-group">
              <h3 className="inspector-sub">{group.title}</h3>
              <dl className="sheet-keys">
                {group.rows.map(([keys, what]) => (
                  <div key={keys} className="sheet-row">
                    <dt><kbd>{keys}</kbd></dt>
                    <dd>{what}</dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </div>
        <p className="muted desc sheet-note">The palette lists everything else, including the settings pages.</p>
      </div>
    </div>
  )
}
