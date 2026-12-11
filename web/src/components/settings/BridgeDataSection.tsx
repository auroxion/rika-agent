import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { Group, Notice, Panel, Row } from './controls'

/**
 * Backups, restores, imports and the encrypted store.
 *
 * The bridge writes every file at a path the user chooses, so nothing leaves the
 * machine. The destructive routes each demand their own explicit confirmation:
 * a restore replaces the store, an import replaces everything, a reset removes
 * it. The bridge also takes a safety copy before a restore or import, and this
 * panel reports where that copy landed rather than assuming it happened.
 */

const IMPORT_CONFIRMATION = 'IMPORT_AIRA_DESKTOP_DATA'
const RESET_CONFIRMATION = 'RESET_AIRA_DESKTOP_DATA'

interface SecurityStatus {
  encrypted: boolean
  locked: boolean
}

interface RestoreResult {
  restored?: string
  imported?: string
  safety_backup_path?: string | null
}

export function BridgeDataSection() {
  const config = useMemo(() => bridgeConfig(), [])
  const [security, setSecurity] = useState<SecurityStatus | null>(null)
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [backupPath, setBackupPath] = useState('')
  const [archivePath, setArchivePath] = useState('')
  const [restorePath, setRestorePath] = useState('')
  const [importPath, setImportPath] = useState('')
  const [importConfirm, setImportConfirm] = useState('')
  const [resetConfirm, setResetConfirm] = useState('')
  const [restoreChecked, setRestoreChecked] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | undefined>()
  const [done, setDone] = useState<string | undefined>()

  const readStatus = useCallback(async () => {
    if (!config) return
    try {
      setSecurity(await bridgeFetch<SecurityStatus>(config, '/api/security/status'))
    } catch {
      setSecurity(null)
    }
  }, [config])

  useEffect(() => { void readStatus() }, [readStatus])

  const run = async (label: string, endpoint: string, payload: Record<string, unknown>, success: (body: RestoreResult) => string) => {
    if (!config) return
    setBusy(label)
    setError(undefined)
    setDone(undefined)
    try {
      const body = await bridgeFetch<RestoreResult>(config, endpoint, { method: 'POST', body: JSON.stringify(payload) })
      setDone(success(body))
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that change.')
    } finally {
      setBusy(null)
    }
  }

  if (!config) {
    return (
      <Panel title="Data control" intro="Backups and exports are written by the Aira runtime.">
        <Notice>Backups and exports are written by the Aira runtime, which is not connected. Nothing can be backed up or exported here until it is.</Notice>
      </Panel>
    )
  }

  const encryptionReady = password.length >= 8 && password === confirmPassword

  return (
    <Panel
      title="Data control"
      intro="These write a file on this machine, at a path you choose. Nothing leaves the computer."
    >
      {error && <Notice tone="warn">{error}</Notice>}
      {done && <Notice>{done}</Notice>}

      <Group title="Encrypted local store">
        <Row
          title="Local encryption"
          hint={
            security === null
              ? 'Reading the store state from the bridge.'
              : security.encrypted
                ? 'The store is encrypted. Locking it now closes the app until you open it again.'
                : 'Encrypt conversations, memory and settings with a password you keep. Aira cannot recover it for you.'
          }
        >
          <span className="mono">{security === null ? 'checking…' : security.encrypted ? (security.locked ? 'encrypted · locked' : 'encrypted · unlocked') : 'not encrypted'}</span>
        </Row>
        {security && !security.encrypted && (
          <>
            <Row title="Password" hint="At least eight characters. Stored nowhere but in your head." stacked>
              <input
                className="input"
                type="password"
                aria-label="Encryption password"
                autoComplete="new-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </Row>
            <Row title="Repeat password" stacked>
              <input
                className="input"
                type="password"
                aria-label="Repeat encryption password"
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(event) => setConfirmPassword(event.target.value)}
              />
            </Row>
            <div className="row-actions">
              <button
                type="button"
                className="btn btn-sm btn-primary"
                disabled={!encryptionReady || busy === 'encrypt'}
                onClick={() => void run('encrypt', '/api/security/enable', { password }, () => 'Local store encrypted.').then(() => {
                  setPassword('')
                  setConfirmPassword('')
                  void readStatus()
                })}
              >
                Turn on encryption
              </button>
            </div>
            {password.length > 0 && !encryptionReady && (
              <p className="field-hint">{password.length < 8 ? 'Use at least eight characters.' : 'The two passwords differ.'}</p>
            )}
          </>
        )}
        {security?.encrypted && !security.locked && (
          <div className="row-actions">
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy === 'lock'}
              onClick={() => void run('lock', '/api/security/lock', {}, () => 'Store locked. Reload to open it.').then(() => void readStatus())}
            >
              Lock now
            </button>
          </div>
        )}
      </Group>

      <Group title="Backup">
        <Row title="Back up the local store" hint="A copy of conversations, memory and settings you can restore later." stacked>
          <input
            className="input mono"
            aria-label="Backup destination"
            placeholder="/home/you/aira-backup.db"
            value={backupPath}
            onChange={(event) => setBackupPath(event.target.value)}
          />
        </Row>
        <div className="row-actions">
          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={busy === 'backup' || !backupPath.trim()}
            onClick={() => void run('backup', '/api/recovery/backup', { destination: backupPath.trim() }, (body) => `Backup written to ${(body as unknown as { backup_path?: string }).backup_path ?? backupPath.trim()}`)}
          >
            Create backup
          </button>
        </div>
      </Group>

      <Group title="Export everything">
        <Row
          title="Write a full archive"
          hint="Everything the runtime keeps, in one file. Unavailable while encrypted local storage is on, which uses the backup above instead."
          stacked
        >
          <input
            className="input mono"
            aria-label="Archive destination"
            placeholder="/home/you/aira-export.tar"
            value={archivePath}
            onChange={(event) => setArchivePath(event.target.value)}
          />
        </Row>
        <div className="row-actions">
          <button
            type="button"
            className="btn btn-sm"
            disabled={busy === 'archive' || !archivePath.trim()}
            onClick={() => void run('archive', '/api/recovery/export-full', { destination: archivePath.trim() }, (body) => `Archive written to ${(body as unknown as { archive_path?: string }).archive_path ?? archivePath.trim()}`)}
          >
            Export all data
          </button>
        </div>
      </Group>

      <Group title="Restore a backup" hint="Replaces the current store. The bridge copies the current one aside first and tells you where.">
        <Row title="Backup file" stacked>
          <input
            className="input mono"
            aria-label="Backup to restore"
            placeholder="/home/you/aira-backup.db"
            value={restorePath}
            onChange={(event) => setRestorePath(event.target.value)}
          />
        </Row>
        <label className="check-row">
          <input type="checkbox" checked={restoreChecked} onChange={(event) => setRestoreChecked(event.target.checked)} />
          <span>I understand this replaces the conversations, memory and settings this Aira has now.</span>
        </label>
        <div className="row-actions">
          <button
            type="button"
            className="btn btn-sm btn-danger"
            disabled={busy === 'restore' || !restorePath.trim() || !restoreChecked}
            onClick={() => void run('restore', '/api/recovery/restore', { source: restorePath.trim() }, (body) =>
              body.safety_backup_path ? `Restored. The previous store is at ${body.safety_backup_path}` : 'Restored.')}
          >
            Restore this backup
          </button>
        </div>
      </Group>

      <Group title="Import a full archive" hint="Replaces everything Aira keeps locally, including this app's profile.">
        <Row title="Archive file" stacked>
          <input
            className="input mono"
            aria-label="Archive to import"
            placeholder="/home/you/aira-export.tar"
            value={importPath}
            onChange={(event) => setImportPath(event.target.value)}
          />
        </Row>
        <Row title="Type the confirmation" hint={IMPORT_CONFIRMATION} stacked>
          <input
            className="input mono"
            aria-label="Import confirmation"
            placeholder={IMPORT_CONFIRMATION}
            value={importConfirm}
            onChange={(event) => setImportConfirm(event.target.value)}
          />
        </Row>
        <div className="row-actions">
          <button
            type="button"
            className="btn btn-sm btn-danger"
            disabled={busy === 'import' || !importPath.trim() || importConfirm !== IMPORT_CONFIRMATION}
            onClick={() => void run('import', '/api/recovery/import-full', { source: importPath.trim(), confirmation: importConfirm }, (body) =>
              body.safety_backup_path ? `Imported. The previous data is at ${body.safety_backup_path}` : 'Imported.')}
          >
            Import and replace all data
          </button>
        </div>
      </Group>

      <Group title="Reset" hint="Removes Aira's local data and starts over. Only available for Aira's own default data directory.">
        <Row title="Type the confirmation" hint={RESET_CONFIRMATION} stacked>
          <input
            className="input mono"
            aria-label="Reset confirmation"
            placeholder={RESET_CONFIRMATION}
            value={resetConfirm}
            onChange={(event) => setResetConfirm(event.target.value)}
          />
        </Row>
        <div className="row-actions">
          <button
            type="button"
            className="btn btn-sm btn-danger"
            disabled={busy === 'reset' || resetConfirm !== RESET_CONFIRMATION}
            onClick={() => void run('reset', '/api/recovery/reset', { confirmation: resetConfirm }, () => 'Reset. Reloading.').then(() => {
              setTimeout(() => window.location.reload(), 800)
            })}
          >
            Reset local data
          </button>
        </div>
      </Group>
    </Panel>
  )
}
