import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../../lib/api'
import { downloadText } from '../../lib/clipboard'
import { createBackup, restoreBackup } from '../../lib/settings/backup'
import { useBots } from '../../lib/store/bots'
import { useChats } from '../../lib/store/chats'
import { useModels } from '../../lib/store/models'
import { useProjects } from '../../lib/store/projects'
import { SETTINGS_STORAGE_KEY, settingsSnapshot, useSettings } from '../../lib/store/settings'
import { useSkills } from '../../lib/store/skills'
import { useThread } from '../../lib/store/thread'
import { reportError, useUi } from '../../lib/store/ui'
import { ConfirmDialog } from '../common/ConfirmDialog'
import { Icon } from '../common/Icon'
import { Group, Notice, Panel, Row, Slider, Switch } from './controls'

export function MemorySection() {
  const m = useSettings((s) => s.memory)
  const patch = useSettings((s) => s.patch)
  const set = (change: Partial<typeof m>) => patch('memory', change)
  return (
    <Panel title="Memory" intro="Project memory is a short notes file that each project keeps between chats.">
      <Group>
        <Row title="Use project memory" hint="Chats in a project can read its memory and instructions. Per-chat switches still apply.">
          <Switch label="Use project memory" checked={m.enabled} onChange={(v) => set({ enabled: v })} />
        </Row>
        <Row title="Add notes automatically" hint="After an answer, one line is added to the project memory if it is new." disabled={!m.enabled}>
          <Switch label="Add notes automatically" disabled={!m.enabled} checked={m.autoAdd} onChange={(v) => set({ autoAdd: v })} />
        </Row>
        <Row title="Duplicate sensitivity" hint="A new note is skipped when at least this share of its words already appear in an existing note." disabled={!m.enabled || !m.autoAdd}>
          <Slider label="Duplicate sensitivity" min={0.5} max={1} step={0.05} disabled={!m.enabled || !m.autoAdd} value={m.dedupeThreshold} format={(v) => `${Math.round(v * 100)}%`} onChange={(v) => set({ dedupeThreshold: v })} />
        </Row>
        <p className="field-hint">Edit a project's memory from its page. <Link to="/projects" className="link">Open projects</Link></p>
      </Group>
    </Panel>
  )
}

export function SkillsSection() {
  const enabled = useSettings((s) => s.skills.enabled)
  const patch = useSettings((s) => s.patch)
  const skills = useSkills((s) => s.skills)
  const load = useSkills((s) => s.load)
  const toggle = useSkills((s) => s.toggle)
  useEffect(() => { void load() }, [load])
  return (
    <Panel title="Skills" intro="Skills are saved instructions you call with @ in the message box.">
      <Group>
        <Row
          title="Allow skills"
          hint="Hides the @ menu in this app. The runtime applies a skill only when a message carries one, so this switch decides what you can pick here, not what the runtime accepts."
        >
          <Switch label="Allow skills" checked={enabled} onChange={(v) => patch('skills', { enabled: v })} />
        </Row>
      </Group>
      <Group title="Installed" action={<Link to="/skills" className="btn btn-sm">Manage skills</Link>}>
        <ul className="plainlist">
          {skills.map((s) => (
            <li key={s.id} className="setting-row" data-disabled={enabled ? undefined : 'true'}>
              <div className="setting-text">
                <p className="setting-title">{s.name} <span className="mono muted">@{s.trigger}</span></p>
                <p className="setting-hint desc">{s.description}</p>
              </div>
              <div className="setting-control">
                <Switch label={`Use ${s.name}`} disabled={!enabled} checked={s.enabled} onChange={(v) => void toggle(s.id, v).catch(reportError)} />
              </div>
            </li>
          ))}
        </ul>
      </Group>
    </Panel>
  )
}

function formatBytes(n: number): string {
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`
  if (n >= 1024 ** 2) return `${(n / 1024 ** 2).toFixed(1)} MB`
  return `${Math.max(1, Math.round(n / 1024))} KB`
}

export function DataSection() {
  const toast = useUi((s) => s.toast)
  const fileRef = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState<'backup' | 'restore' | 'clear' | null>(null)
  const [pending, setPending] = useState<{ name: string; text: string } | null>(null)
  const [confirmClear, setConfirmClear] = useState(false)
  const [usage, setUsage] = useState<{ used: number; quota: number } | null>(null)

  useEffect(() => {
    void navigator.storage?.estimate?.().then((e) => {
      if (typeof e.usage === 'number' && typeof e.quota === 'number') setUsage({ used: e.usage, quota: e.quota })
    }).catch(() => undefined)
  }, [busy])

  const refreshStores = async () => {
    useThread.getState().reset()
    await Promise.all([useChats.getState().load(true), useProjects.getState().load(true), useSkills.getState().load(true), useBots.getState().load(true)])
  }

  const backup = async () => {
    setBusy('backup')
    try {
      downloadText(`relay-backup-${new Date().toISOString().slice(0, 10)}.json`, await createBackup(settingsSnapshot()), 'application/json')
      toast('Backup downloaded. API keys are not included.')
    } catch (error) {
      reportError(error)
    } finally {
      setBusy(null)
    }
  }

  const onFile = async (file: File | undefined) => {
    if (!file) return
    if (file.size > 64 * 1024 * 1024) { toast('That file is larger than 64 MB.', 'error'); return }
    try {
      setPending({ name: file.name, text: await file.text() })
    } catch (error) {
      reportError(error)
    }
  }

  const restore = async () => {
    if (!pending) return
    const { text } = pending
    setPending(null)
    setBusy('restore')
    try {
      const result = await restoreBackup(text, settingsSnapshot())
      useSettings.getState().load(result.settings)
      await refreshStores()
      toast(`Restored ${result.summary.chats} chats, ${result.summary.projects} projects, ${result.summary.skills} skills and ${result.summary.bots} chatbots.`)
    } catch (error) {
      reportError(error)
    } finally {
      setBusy(null)
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const clearAll = async () => {
    setConfirmClear(false)
    setBusy('clear')
    try {
      await api.data.clearAll()
      useSettings.getState().reset()
      useModels.setState({ lists: {} })
      localStorage.removeItem(SETTINGS_STORAGE_KEY)
      localStorage.removeItem('relay.models')
      localStorage.removeItem('relay.demo')
      await refreshStores()
      window.location.assign('/')
    } catch (error) {
      reportError(error)
      setBusy(null)
    }
  }

  return (
    <Panel title="Data control" intro="Everything Aira stores lives in this browser. You can take a copy, load one back, or wipe it.">
      <Group title="Backup and restore">
        <Row title="Download a backup" hint="Chats, projects, skills, chatbots and settings as one JSON file. API keys and tokens are never included.">
          <button type="button" className="btn" disabled={busy !== null} onClick={() => void backup()}><Icon name="download" size={16} /> Download</button>
        </Row>
        <Row title="Restore from a backup" hint="Replaces your chats, projects, skills and chatbots with the contents of the file. Keys already saved here stay.">
          <>
            <input ref={fileRef} type="file" accept="application/json,.json" className="sr-only" aria-label="Choose a backup file" tabIndex={-1} onChange={(e) => void onFile(e.target.files?.[0])} />
            <button type="button" className="btn" disabled={busy !== null} onClick={() => fileRef.current?.click()}><Icon name="upload" size={16} /> Choose file</button>
          </>
        </Row>
      </Group>

      <Group title="Storage">
        <Row title="Used in this browser" hint="Includes chats, attachments, cached model lists and saved keys.">
          <span className="mono setting-value">{usage ? `${formatBytes(usage.used)} of ${formatBytes(usage.quota)}` : 'Not reported'}</span>
        </Row>
      </Group>

      <Group title="Delete">
        <Notice tone="warn">Deleting removes chats, projects, skills, chatbots, settings and every saved key or token. Download a backup first if you want to keep any of it.</Notice>
        <Row title="Delete all data" hint="This cannot be undone.">
          <button type="button" className="btn btn-danger" disabled={busy !== null} onClick={() => setConfirmClear(true)}><Icon name="trash" size={16} /> Delete everything</button>
        </Row>
      </Group>

      <ConfirmDialog
        open={pending !== null}
        title="Replace your data with this backup?"
        body={`${pending?.name ?? 'The file'} will replace every chat, project, skill and chatbot stored here. Download a backup first if you need the current data.`}
        confirmLabel="Restore"
        onCancel={() => { setPending(null); if (fileRef.current) fileRef.current.value = '' }}
        onConfirm={() => void restore()}
      />
      <ConfirmDialog
        open={confirmClear}
        title="Delete all local data?"
        body="Every chat, project, skill, chatbot, setting and saved key in this browser is removed."
        confirmLabel="Delete everything"
        onCancel={() => setConfirmClear(false)}
        onConfirm={() => void clearAll()}
      />
    </Panel>
  )
}
