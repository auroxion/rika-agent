import { useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ConfirmDialog } from '../components/common/ConfirmDialog'
import { EmptyState, ErrorState, NotFoundState, SkeletonRows } from '../components/common/States'
import { Icon } from '../components/common/Icon'
import { Menu } from '../components/common/Menu'
import { TopBar } from '../components/shell/TopBar'
import { ApiError } from '../lib/api'
import type { Chat, Folder, Project } from '../lib/api/types'
import { formatRelative } from '../lib/format'
import { useLenis } from '../lib/hooks/useLenis'
import { useChats } from '../lib/store/chats'
import { useProjects } from '../lib/store/projects'
import { useSettings } from '../lib/store/settings'
import { reportError, useUi } from '../lib/store/ui'

const DRAG_TYPE = 'application/x-relay-chat'
type Section = 'chats' | 'memory' | 'instructions'

function ChatLink({ chat }: { chat: Chat }) {
  const setScope = useChats((s) => s.setMemoryScope)
  const shared = chat.memoryScope === 'project'
  return (
    <li
      className="tree-chat"
      draggable
      onDragStart={(e: DragEvent) => {
        e.dataTransfer.setData(DRAG_TYPE, chat.id)
        e.dataTransfer.effectAllowed = 'move'
      }}
    >
      <Link to={`/c/${chat.id}`} className="tree-chat-link">
        <Icon name="chat" size={16} />
        <span className="tree-chat-title">{chat.title}</span>
        <span className="muted tree-chat-meta">{formatRelative(chat.updatedAt)}</span>
      </Link>
      <label className="memory-toggle" title="When on, this chat reads the project memory and adds its summaries to it.">
        <span className="muted">Memory</span>
        <span className="switch-hit">
          <button type="button" role="switch" aria-checked={shared} aria-label={`Share project memory with ${chat.title}`} className="switch" onClick={() => void setScope(chat.id, shared ? 'none' : 'project')} />
        </span>
      </label>
    </li>
  )
}

interface TreeProps {
  project: Project
  chats: Chat[]
  parentId: string | null
  depth: number
}

function FolderTree({ project, chats, parentId, depth }: TreeProps) {
  const { addFolder, renameFolder, deleteFolder, moveChat } = useProjects.getState()
  const [adding, setAdding] = useState(false)
  const [name, setName] = useState('')
  const [renaming, setRenaming] = useState<string | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [over, setOver] = useState<string | null>(null)
  const [doomed, setDoomed] = useState<Folder | null>(null)
  const folders = project.folders.filter((f) => f.parentId === parentId)
  const here = chats.filter((c) => (c.folderId ?? null) === parentId)

  const drop = (e: DragEvent, folderId: string | null) => {
    e.preventDefault()
    e.stopPropagation()
    setOver(null)
    const id = e.dataTransfer.getData(DRAG_TYPE)
    const chat = chats.find((c) => c.id === id)
    if (chat && (chat.folderId ?? null) !== folderId) void moveChat(project.id, id, folderId ?? undefined)
  }

  const submitFolder = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await addFolder(project.id, name, parentId)
      setName('')
      setAdding(false)
    } catch (err) {
      reportError(err instanceof ApiError ? err : err)
    }
  }

  return (
    <div className="tree" data-depth={depth}>
      <ul className="tree-list">
        {folders.map((f) => (
          <li key={f.id} className="tree-folder" data-over={over === f.id} onDragOver={(e) => { if (e.dataTransfer.types.includes(DRAG_TYPE)) { e.preventDefault(); e.stopPropagation(); setOver(f.id) } }} onDragLeave={() => setOver(null)} onDrop={(e) => drop(e, f.id)}>
            <div className="tree-folder-head">
              <Icon name="folder" size={16} />
              {renaming === f.id ? (
                <input
                  className="input tree-input"
                  autoFocus
                  value={renameValue}
                  aria-label="Folder name"
                  maxLength={48}
                  onChange={(e) => setRenameValue(e.target.value)}
                  onBlur={() => setRenaming(null)}
                  onKeyDown={async (e) => {
                    if (e.key === 'Escape') setRenaming(null)
                    if (e.key === 'Enter') {
                      try { await renameFolder(project.id, f.id, renameValue); setRenaming(null) } catch (err) { reportError(err) }
                    }
                  }}
                />
              ) : (
                <span className="tree-folder-name">{f.name}</span>
              )}
              <Menu
                label={`Actions for folder ${f.name}`}
                items={[
                  { label: 'Rename', icon: 'edit', onSelect: () => { setRenameValue(f.name); setRenaming(f.id) } },
                  { label: 'Delete folder', icon: 'trash', danger: true, onSelect: () => setDoomed(f) },
                ]}
              />
            </div>
            {depth < 2 && <FolderTree project={project} chats={chats} parentId={f.id} depth={depth + 1} />}
            {depth >= 2 && <ul className="tree-list">{chats.filter((c) => c.folderId === f.id).map((c) => <ChatLink key={c.id} chat={c} />)}</ul>}
          </li>
        ))}
      </ul>

      <ul
        className="tree-list tree-chats"
        data-over={over === 'root'}
        onDragOver={(e) => { if (e.dataTransfer.types.includes(DRAG_TYPE)) { e.preventDefault(); setOver('root') } }}
        onDragLeave={() => setOver(null)}
        onDrop={(e) => drop(e, parentId)}
      >
        {here.map((c) => <ChatLink key={c.id} chat={c} />)}
      </ul>

      {depth < 2 && (adding ? (
        <form className="tree-add" onSubmit={submitFolder}>
          <label className="sr-only" htmlFor={`folder-${parentId ?? 'root'}`}>Folder name</label>
          <input id={`folder-${parentId ?? 'root'}`} className="input tree-input" value={name} autoFocus maxLength={48} placeholder="Folder name" onChange={(e) => setName(e.target.value)} />
          <button type="submit" className="btn btn-sm btn-primary" disabled={!name.trim()}>Add</button>
          <button type="button" className="btn btn-sm" onClick={() => { setAdding(false); setName('') }}>Cancel</button>
        </form>
      ) : (
        <button type="button" className="btn btn-sm btn-quiet tree-new" onClick={() => setAdding(true)}>
          <Icon name="plus" size={14} /> {parentId ? 'Subfolder' : 'New folder'}
        </button>
      ))}

      <ConfirmDialog
        open={doomed !== null}
        title="Delete this folder?"
        body={`"${doomed?.name ?? ''}" and its subfolders are removed. Chats inside move up one level and are not deleted.`}
        confirmLabel="Delete folder"
        onCancel={() => setDoomed(null)}
        onConfirm={async () => {
          const target = doomed
          setDoomed(null)
          if (target) {
            try { await deleteFolder(project.id, target.id) } catch (err) { reportError(err) }
          }
        }}
      />
    </div>
  )
}

function FileEditor({ id, label, hint, value, mono, onSave, placeholder }: { id: string; label: string; hint: string; value: string; mono?: boolean; placeholder: string; onSave: (value: string) => Promise<void> }) {
  const [draft, setDraft] = useState(value)
  const [saving, setSaving] = useState(false)
  const dirty = draft !== value
  useEffect(() => setDraft(value), [value])
  return (
    <form
      className="editor"
      onSubmit={async (e) => {
        e.preventDefault()
        setSaving(true)
        try { await onSave(draft) } catch (err) { reportError(err) } finally { setSaving(false) }
      }}
    >
      <div className="field">
        <label htmlFor={id}>{label}</label>
        <textarea id={id} className={`textarea editor-area${mono ? ' mono' : ''}`} value={draft} spellCheck={!mono} placeholder={placeholder} onChange={(e) => setDraft(e.target.value)} />
        <p className="field-hint">{hint}</p>
      </div>
      <div className="form-actions">
        <span className="muted editor-count">{draft.length.toLocaleString('en-US')} characters{dirty ? ' · unsaved' : ''}</span>
        <button type="button" className="btn" disabled={!dirty || saving} onClick={() => setDraft(value)}>Revert</button>
        <button type="submit" className="btn btn-primary" disabled={!dirty || saving}>{saving ? 'Saving' : 'Save'}</button>
      </div>
    </form>
  )
}

export function ProjectDetailPage() {
  const { projectId } = useParams()
  const navigate = useNavigate()
  const projects = useProjects((s) => s.projects)
  const status = useProjects((s) => s.status)
  const error = useProjects((s) => s.error)
  const load = useProjects((s) => s.load)
  const update = useProjects((s) => s.update)
  const remove = useProjects((s) => s.remove)
  const chats = useChats((s) => s.chats)
  const loadChats = useChats((s) => s.load)
  const createChat = useChats((s) => s.create)
  const defaultMode = useSettings((s) => s.generation.defaultMode)
  const toast = useUi((s) => s.toast)
  const [section, setSection] = useState<Section>('chats')
  const [confirm, setConfirm] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [nameDraft, setNameDraft] = useState('')
  const scroll = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  useLenis(scroll, inner)

  useEffect(() => {
    void load()
    void loadChats()
  }, [load, loadChats])

  const project = projects.find((p) => p.id === projectId)
  const projectChats = useMemo(() => chats.filter((c) => c.projectId === projectId), [chats, projectId])
  const entries = useMemo(() => (project?.memory ?? '').split('\n').filter((l) => l.startsWith('- ')).length, [project?.memory])

  if (status === 'loading' || status === 'idle') {
    return <div className="page"><TopBar title="Project" /><div className="page-scroll"><div className="page-col"><SkeletonRows rows={5} /></div></div></div>
  }
  if (status === 'error') {
    return <div className="page"><TopBar title="Project" /><div className="page-scroll"><ErrorState message={error ?? 'Could not load this project.'} onRetry={() => void load(true)} /></div></div>
  }
  if (!project) {
    return <div className="page"><TopBar title="Not found" /><div className="page-scroll"><NotFoundState what="project" /></div></div>
  }

  const newChat = async () => {
    try {
      const chat = await createChat({ projectId: project.id, mode: defaultMode })
      await load(true)
      navigate(`/c/${chat.id}`)
    } catch (err) {
      reportError(err)
    }
  }

  const saveName = async () => {
    setRenaming(false)
    if (nameDraft.trim() === project.name) return
    try { await update(project.id, { name: nameDraft }) } catch (err) { reportError(err) }
  }

  return (
    <div className="page">
      <TopBar
        title={
          renaming ? (
            <input className="input project-rename" autoFocus value={nameDraft} maxLength={60} aria-label="Project name" onChange={(e) => setNameDraft(e.target.value)} onBlur={saveName} onKeyDown={(e) => { if (e.key === 'Enter') void saveName(); if (e.key === 'Escape') setRenaming(false) }} />
          ) : (
            <h1 className="page-title">{project.name}</h1>
          )
        }
      >
        <Menu label="Project actions" items={[
          { label: 'Rename', icon: 'edit', onSelect: () => { setNameDraft(project.name); setRenaming(true) } },
          { label: 'Delete project', icon: 'trash', danger: true, onSelect: () => setConfirm(true) },
        ]} />
        <button type="button" className="btn btn-primary btn-sm" onClick={newChat}><Icon name="plus" size={16} /> New chat</button>
      </TopBar>

      <div className="page-scroll" ref={scroll}>
        <div className="page-col wide" ref={inner}>
          <div className="segmented section-switch" role="group" aria-label="Project sections">
            {(['chats', 'memory', 'instructions'] as Section[]).map((s) => (
              <button key={s} type="button" aria-pressed={section === s} onClick={() => setSection(s)}>{s[0]?.toUpperCase()}{s.slice(1)}</button>
            ))}
          </div>

          <div className="project-grid" data-section={section}>
            <section className="project-pane pane-chats" aria-label="Chats and folders">
              <h2 className="pane-title">Chats</h2>
              {projectChats.length === 0 && project.folders.length === 0 ? (
                <EmptyState icon="chat" title="No chats in this folder" body="Start a chat here, or drag one from the sidebar onto this project." action={<button type="button" className="btn" onClick={newChat}><Icon name="plus" size={16} /> New chat</button>} />
              ) : null}
              <FolderTree project={project} chats={projectChats} parentId={null} depth={0} />
            </section>

            <section className="project-pane pane-memory" aria-label="Memory file">
              <h2 className="pane-title">Memory <span className="muted pane-count">{entries} {entries === 1 ? 'entry' : 'entries'}</span></h2>
              <FileEditor
                id="project-memory"
                label="PROJECT_MEMORY.md"
                hint="Agent runs inside this project append one line per answer. Lines that repeat an earlier entry are skipped."
                value={project.memory}
                mono
                placeholder="- 2026-10-07 | Chat title | A decision or fact worth remembering"
                onSave={async (value) => { await update(project.id, { memory: value }); toast('Memory saved.') }}
              />
            </section>

            <section className="project-pane pane-instructions" aria-label="Instruction file">
              <h2 className="pane-title">Instructions</h2>
              <FileEditor
                id="project-instructions"
                label="INSTRUCTIONS.md"
                hint="Standing guidance for every chat in this project. Agent runs can read it as a file."
                value={project.instruction}
                placeholder="Answer in British English. Prefer primary sources. Keep code examples under 40 lines."
                onSave={async (value) => { await update(project.id, { instruction: value }); toast('Instructions saved.') }}
              />
            </section>
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={confirm}
        title="Delete this project?"
        body={`"${project.name}", its folders, memory and instructions are removed. Its chats stay and move out of the project.`}
        confirmLabel="Delete project"
        onCancel={() => setConfirm(false)}
        onConfirm={async () => {
          setConfirm(false)
          try { await remove(project.id); navigate('/projects') } catch (err) { reportError(err) }
        }}
      />
    </div>
  )
}
