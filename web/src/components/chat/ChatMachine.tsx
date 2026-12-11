import { useEffect, useState } from 'react'
import { bridgeConfig } from '../../lib/bridge/config'
import { useChatMachine } from '../../lib/bridge/machine'
import { Icon } from '../common/Icon'

/**
 * The chat's guest machine in the details panel: what it is, a frame of its
 * display, and the snapshots you can roll back to. Snapshot and restore are the
 * only writes; everything else is read from the bridge.
 */
export function ChatMachine({ chatId }: { chatId: string }) {
  const status = useChatMachine((s) => s.status)
  const snapshots = useChatMachine((s) => s.snapshots)
  const preview = useChatMachine((s) => s.preview)
  const previewError = useChatMachine((s) => s.previewError)
  const error = useChatMachine((s) => s.error)
  const busy = useChatMachine((s) => s.busy)
  const previewing = useChatMachine((s) => s.previewing)
  const load = useChatMachine((s) => s.load)
  const refreshPreview = useChatMachine((s) => s.refreshPreview)
  const createSnapshot = useChatMachine((s) => s.createSnapshot)
  const restoreSnapshot = useChatMachine((s) => s.restoreSnapshot)
  const moveClipboard = useChatMachine((s) => s.moveClipboard)
  const [name, setName] = useState('')
  const [confirming, setConfirming] = useState('')

  useEffect(() => {
    if (bridgeConfig()) void load(chatId)
  }, [chatId, load])

  if (!bridgeConfig()) return null

  const running = status?.machine_running ?? false
  const config = status?.effective_configuration

  return (
    <>
      <h3 className="inspector-sub">Machine</h3>
      {status ? (
        <p className="muted desc">
          {running
            ? `Running${config ? ` · ${(config.memory_mb / 1024).toFixed(config.memory_mb % 1024 === 0 ? 0 : 1)} GB · ${config.cpu_cores} cores · internet ${config.internet ? 'on' : 'off'}` : ''}`
            : 'No machine is running for this chat yet. It starts when a task first needs one.'}
        </p>
      ) : (
        <p className="muted desc">Reading the machine.</p>
      )}
      {status?.restore_note && <p className="muted desc">{status.restore_note}</p>}
      {error && <p className="muted desc" role="status">{error}</p>}

      {running && (
        <>
          <div className="machine-preview">
            {preview ? (
              <img
                src={`data:image/png;base64,${preview.png_base64}`}
                alt="The chat machine's display"
                width={preview.width}
                height={preview.height}
              />
            ) : (
              <p className="muted desc">{previewError || 'No frame yet.'}</p>
            )}
            <div className="inspector-actions">
              <button type="button" className="btn btn-sm" disabled={previewing} onClick={() => void refreshPreview()}>
                <Icon name="monitor" size={15} /> {previewing ? 'Reading…' : preview ? 'Refresh preview' : 'Show the display'}
              </button>
              {preview && <span className="muted desc">{new Date(preview.captured_at).toLocaleTimeString()}</span>}
            </div>
          </div>

          <h3 className="inspector-sub">Clipboard</h3>
          {(() => {
            // The host end needs a clipboard tool the desktop session provides. When
            // it cannot work, the reason is shown instead of a button that fails.
            const host = status?.host_clipboard
            const usable = host?.available ?? false
            const why = host?.reason || 'this machine has no clipboard the app can reach'
            return (
              <>
                <div className="inspector-actions">
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={!usable || busy === 'to_host'}
                    title={usable ? undefined : why}
                    onClick={() => void moveClipboard('to_host')}
                  >
                    <Icon name="copy" size={15} /> {busy === 'to_host' ? 'Copying…' : 'Copy to my machine'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={!usable || busy === 'to_sandbox'}
                    title={usable ? undefined : why}
                    onClick={() => void moveClipboard('to_sandbox')}
                  >
                    <Icon name="upload" size={15} /> {busy === 'to_sandbox' ? 'Pasting…' : 'Paste from my machine'}
                  </button>
                </div>
                <p className="muted desc">
                  {usable
                    ? 'Moves text between this machine and the sandbox. Nothing is added to the conversation.'
                    : `These need a clipboard on this machine: ${why}.`}
                </p>
              </>
            )
          })()}

          <h3 className="inspector-sub">Snapshots</h3>
          {snapshots.length === 0 ? (
            <p className="muted desc">No snapshots yet. One taken now is a point you can come back to.</p>
          ) : (
            <ul className="machine-snapshots">
              {snapshots.map((snapshot) => (
                <li key={snapshot}>
                  <span className="mono">{snapshot}</span>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy === snapshot}
                    onClick={() => {
                      if (confirming !== snapshot) {
                        setConfirming(snapshot)
                        return
                      }
                      setConfirming('')
                      void restoreSnapshot(snapshot)
                    }}
                  >
                    {busy === snapshot ? 'Restoring…' : confirming === snapshot ? 'Lose current state?' : 'Restore'}
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="machine-create">
            <input
              className="input"
              value={name}
              placeholder="snapshot-name"
              aria-label="Snapshot name"
              onChange={(event) => setName(event.target.value.replace(/[^A-Za-z0-9_.-]/g, ''))}
            />
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy === 'create' || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,38}$/.test(name)}
              onClick={() => {
                void createSnapshot(name).then((ok) => {
                  if (ok) setName('')
                })
              }}
            >
              {busy === 'create' ? 'Taking…' : 'Take snapshot'}
            </button>
          </div>
        </>
      )}
    </>
  )
}
