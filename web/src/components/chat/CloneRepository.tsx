import { useState } from 'react'
import { createPortal } from 'react-dom'
import { cloneRepository, repositoryUrlProblem } from '../../lib/bridge/attachments'
import { useThread } from '../../lib/store/thread'
import { useUi } from '../../lib/store/ui'

/**
 * Clone a repository into the chat from the composer. The bridge does the clone
 * on the host and stages the checkout as an attachment, so what the agent gets
 * is a real working tree rather than a paste of file names.
 */
export function CloneRepository({ onClose }: { onClose: () => void }) {
  const chatId = useThread((s) => s.chatId)
  const toast = useUi((s) => s.toast)
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const problem = url ? repositoryUrlProblem(url) : null

  const submit = async () => {
    if (!chatId || problem || repositoryUrlProblem(url)) {
      toast(problem ?? 'Enter a repository URL.', 'error')
      return
    }
    setBusy(true)
    try {
      const attachment = await cloneRepository(chatId, url)
      toast(`Cloned ${attachment.label}. It goes with your next message.`)
      onClose()
    } catch (error) {
      toast(error instanceof Error ? error.message : 'That repository could not be cloned.', 'error')
    } finally {
      setBusy(false)
    }
  }

  // Portalled: the composer is a form, and a form inside a form is dropped by the
  // browser, which silently turned this dialog's submit into the composer's.
  return createPortal(
    <div className="modal-backdrop" role="presentation" onClick={onClose}>
      <form
        className="modal confirm clone-repo"
        role="dialog"
        aria-modal="true"
        aria-labelledby="clone-title"
        onClick={(event) => event.stopPropagation()}
        onSubmit={(event) => { event.preventDefault(); void submit() }}
      >
        <h2 id="clone-title" className="confirm-title">Clone a git repository</h2>
        <p className="muted desc">
          An HTTPS or SSH URL without credentials. The bridge clones it on this machine and attaches the checkout to this chat.
        </p>
        <input
          className="input mono"
          autoFocus
          value={url}
          placeholder="https://github.com/owner/repo.git"
          aria-label="Repository URL"
          aria-invalid={problem ? 'true' : undefined}
          onChange={(event) => setUrl(event.target.value)}
        />
        {problem && <p className="field-error" role="alert">{problem}</p>}
        <div className="confirm-actions">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn btn-primary" disabled={busy || !url || Boolean(problem)}>
            {busy ? 'Cloning…' : 'Clone and attach'}
          </button>
        </div>
      </form>
    </div>,
    document.body,
  )
}
