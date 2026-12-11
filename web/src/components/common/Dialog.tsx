import { useCallback, useEffect, useId, useRef, type FormEvent, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

/**
 * One dialog shell for the app.
 *
 * A page per action was the pattern everywhere, so adding a bot or a provider
 * meant leaving what you were looking at. Every dialog here behaves the same
 * way: Escape and the backdrop close it, focus moves in and is trapped while it
 * is open and goes back where it came from on close, and the title is what
 * screen readers announce.
 *
 * Pass `onSubmit` for a dialog that is a form: the footer's primary button then
 * submits it, and Enter works the way it does in any form.
 */
interface DialogProps {
  title: string
  description?: ReactNode
  children: ReactNode
  footer?: ReactNode
  onClose: () => void
  onSubmit?: (event: FormEvent<HTMLFormElement>) => void
  size?: 'sm' | 'md' | 'lg'
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

export function Dialog({ title, description, children, footer, onClose, onSubmit, size = 'md' }: DialogProps) {
  const titleId = useId()
  const descId = useId()
  const panel = useRef<HTMLElement | null>(null)
  const returnTo = useRef<HTMLElement | null>(null)
  // A press that starts inside the panel must never dismiss it. The backdrop
  // closes only when the press began and ended on the backdrop itself, which is
  // what a click on the dimmed area means. Testing the press origin instead of
  // stopping propagation on the panel also covers a press that starts on a
  // label or a select and drifts out, and a panel that re-renders mid-press.
  const pressedBackdrop = useRef(false)

  // Escape closes from anywhere in the dialog, including a field with focus.
  const onKeyDown = useCallback(
    (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation()
        onClose()
        return
      }
      if (event.key !== 'Tab' || !panel.current) return
      const items = [...panel.current.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => el.offsetParent !== null)
      if (items.length === 0) return
      const first = items[0]
      const last = items[items.length - 1]
      if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      }
    },
    [onClose],
  )

  useEffect(() => {
    returnTo.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    document.addEventListener('keydown', onKeyDown, true)
    // The first field, then the first control, then the panel itself for a dialog
    // that is only a message. The close button sits first in the DOM and is not
    // what anyone means by "focus the dialog".
    const focus = () => {
      const first = panel.current?.querySelector<HTMLElement>(
        'input:not([disabled]), select:not([disabled]), textarea:not([disabled])',
      )
      const control = panel.current?.querySelector<HTMLElement>(FOCUSABLE)
      ;(first ?? control ?? panel.current)?.focus()
    }
    const frame = requestAnimationFrame(focus)
    return () => {
      cancelAnimationFrame(frame)
      document.removeEventListener('keydown', onKeyDown, true)
      document.body.style.overflow = previousOverflow
      returnTo.current?.focus?.()
    }
  }, [onKeyDown])

  const body = (
    <>
      <header className="dialog-head">
        <h2 id={titleId} className="dialog-title">{title}</h2>
        <button type="button" className="icon-btn dialog-close" aria-label="Close" onClick={onClose}>
          <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
            <path d="m3 3 6 6M9 3 3 9" stroke="currentColor" strokeWidth="1.4" fill="none" />
          </svg>
        </button>
      </header>
      {description && <p id={descId} className="dialog-text muted desc">{description}</p>}
      <div className="dialog-body">{children}</div>
      {footer && <footer className="dialog-actions">{footer}</footer>}
    </>
  )

  const panelProps = {
    ref: panel as React.Ref<never>,
    className: `dialog dialog-${size}`,
    role: 'dialog',
    'aria-modal': true,
    'aria-labelledby': titleId,
    'aria-describedby': description ? descId : undefined,
    tabIndex: -1,
  }

  return createPortal(
    <div
      className="modal-backdrop"
      role="presentation"
      onMouseDown={(event) => {
        pressedBackdrop.current = event.target === event.currentTarget
      }}
      onClick={(event) => {
        const endedOnBackdrop = event.target === event.currentTarget
        if (pressedBackdrop.current && endedOnBackdrop) onClose()
        pressedBackdrop.current = false
      }}
    >
      {onSubmit ? (
        <form {...panelProps} onSubmit={onSubmit}>{body}</form>
      ) : (
        <div {...panelProps}>{body}</div>
      )}
    </div>,
    document.body,
  )
}
