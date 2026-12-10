import { useRef } from 'react'
import { useDialog } from '../../lib/hooks/useDialog'

interface Props {
  open: boolean
  title: string
  body: string
  confirmLabel: string
  onConfirm: () => void
  onCancel: () => void
}

export function ConfirmDialog({ open, title, body, confirmLabel, onConfirm, onCancel }: Props) {
  const ref = useRef<HTMLDivElement>(null)
  useDialog(open, ref, onCancel)
  if (!open) return null
  return (
    <div className="modal-backdrop" onPointerDown={(e) => e.target === e.currentTarget && onCancel()}>
      <div className="modal confirm" role="alertdialog" aria-modal="true" aria-labelledby="confirm-title" aria-describedby="confirm-body" ref={ref} tabIndex={-1}>
        <h2 id="confirm-title" className="confirm-title">{title}</h2>
        <p id="confirm-body" className="desc">{body}</p>
        <div className="confirm-actions">
          <button type="button" className="btn" data-autofocus onClick={onCancel}>Cancel</button>
          <button type="button" className="btn btn-danger" onClick={onConfirm}>{confirmLabel}</button>
        </div>
      </div>
    </div>
  )
}
