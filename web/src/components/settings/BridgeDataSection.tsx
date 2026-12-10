import { useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { Group, Notice, Panel, Row } from './controls'

/**
 * The bridge writes a backup or a full archive to a path on this machine, which is
 * what a desktop app should do: the file stays local and the user chooses where it
 * lands. The Data control page beside this one exported this tab's own storage,
 * which holds nothing once the app is connected, so "Export all data" looked like
 * it worked and produced an empty file.
 */
export function BridgeDataSection() {
  const config = useMemo(() => bridgeConfig(), [])
  const [backupPath, setBackupPath] = useState('')
  const [archivePath, setArchivePath] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | undefined>()
  const [done, setDone] = useState<string | undefined>()

  const run = async (label: string, endpoint: string, destination: string) => {
    if (!config || !destination.trim()) return
    setBusy(label)
    setError(undefined)
    setDone(undefined)
    try {
      const body = await bridgeFetch<{ backup_path?: string; archive_path?: string }>(config, endpoint, {
        method: 'POST',
        body: JSON.stringify({ destination: destination.trim() }),
      })
      setDone(body.backup_path ?? body.archive_path ?? destination.trim())
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'Aira could not write that file.')
    } finally {
      setBusy(null)
    }
  }

  if (!config) {
    return (
      <Panel title="Data control" intro="Backups and exports are written by the Aira runtime.">
        <Notice>Connect this page to a running Aira bridge to back up or export your data. Without one, this tab is showing the offline demo.</Notice>
      </Panel>
    )
  }

  return (
    <Panel
      title="Data control"
      intro="These write a file on this machine, at a path you choose. Nothing leaves the computer."
    >
      {error && <Notice tone="warn">{error}</Notice>}
      {done && <Notice>Written to {done}</Notice>}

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
            onClick={() => void run('backup', '/api/recovery/backup', backupPath)}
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
            onClick={() => void run('archive', '/api/recovery/export-full', archivePath)}
          >
            Export all data
          </button>
        </div>
      </Group>

      <Group title="Restore and reset">
        <Notice>
          Importing an archive, restoring a backup and resetting the store stay in the desktop client for now: each one
          replaces local data, and I would rather wire them behind an explicit confirmation than offer them here half-done.
        </Notice>
      </Group>
    </Panel>
  )
}
