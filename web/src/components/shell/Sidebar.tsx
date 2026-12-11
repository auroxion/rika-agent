import { useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import { APP_NAME, APP_DESCRIPTOR } from '../../config'
import { groupChatsByDate } from '../../lib/format'
import { useChats } from '../../lib/store/chats'
import { useProjects } from '../../lib/store/projects'
import { useSettings } from '../../lib/store/settings'
import { useUi } from '../../lib/store/ui'
import type { Chat, Project } from '../../lib/api/types'
import { ConfirmDialog } from '../common/ConfirmDialog'
import { Icon } from '../common/Icon'
import { Menu, type MenuItem } from '../common/Menu'
import { SkeletonRows } from '../common/States'
import { useCustomization } from '../../lib/bridge/customization'
import { bridgeConfig } from '../../lib/bridge/config'
import { duplicateChat } from '../../lib/bridge/chatTransfer'

const DRAG_TYPE = 'application/x-relay-chat'

function ChatRow({ chat, projects }: { chat: Chat; projects: Project[] }) {
  const go = useNavigate()
  const location = useLocation()
  const rename = useChats((s) => s.rename)
  const remove = useChats((s) => s.remove)
  const moveChat = useProjects((s) => s.moveChat)
  const removeFromProject = useProjects((s) => s.removeChat)
  const setSidebarOpen = useUi((s) => s.setSidebarOpen)
  const toast = useUi((s) => s.toast)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(chat.title)
  const [confirming, setConfirming] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (editing) inputRef.current?.select()
  }, [editing])

  const commit = () => {
    setEditing(false)
    if (draft.trim() && draft.trim() !== chat.title) void rename(chat.id, draft)
    else setDraft(chat.title)
  }

  const items: MenuItem[] = [
    { label: 'Rename', icon: 'edit', onSelect: () => { setDraft(chat.title); setEditing(true) } },
    ...projects
      .filter((p) => p.id !== chat.projectId)
      .slice(0, 6)
      .map<MenuItem>((p) => ({ label: `Move to ${p.name}`, icon: 'folder', onSelect: () => void moveChat(p.id, chat.id) })),
    ...(chat.projectId ? [{ label: 'Remove from project', icon: 'close' as const, onSelect: () => void removeFromProject(chat.projectId as string, chat.id) }] : []),
    ...(bridgeConfig()
      ? [{ label: 'Duplicate', icon: 'copy' as const, onSelect: () => void duplicateChat(chat.id).then((copy) => go(`/c/${copy.id}`)).catch((error: unknown) => toast(error instanceof Error ? error.message : 'That chat could not be duplicated.')) }]
      : []),
    { label: 'Delete', icon: 'trash', danger: true, onSelect: () => setConfirming(true) },
  ]

  const onDragStart = (event: DragEvent) => {
    event.dataTransfer.setData(DRAG_TYPE, chat.id)
    event.dataTransfer.effectAllowed = 'move'
  }

  return (
    <li className="chat-row" draggable={!editing} onDragStart={onDragStart}>
      {editing ? (
        <input
          ref={inputRef}
          className="input chat-rename"
          value={draft}
          maxLength={80}
          aria-label="Chat title"
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') commit()
            if (e.key === 'Escape') { setDraft(chat.title); setEditing(false) }
          }}
        />
      ) : (
        <NavLink to={`/c/${chat.id}`} className="chat-link" onClick={() => setSidebarOpen(false)} title={chat.title}>
          <span className="chat-title">{chat.title}</span>
        </NavLink>
      )}
      {!editing && <Menu label={`Actions for ${chat.title}`} items={items} className="chat-menu" />}
      <ConfirmDialog
        open={confirming}
        title="Delete this chat?"
        body={`"${chat.title}" and its messages will be removed from this browser. This cannot be undone.`}
        confirmLabel="Delete chat"
        onCancel={() => setConfirming(false)}
        onConfirm={async () => {
          setConfirming(false)
          const ok = await remove(chat.id)
          if (ok && location.pathname === `/c/${chat.id}`) go('/')
        }}
      />
    </li>
  )
}

function ProjectGroup({ project, chats, projects }: { project: Project; chats: Chat[]; projects: Project[] }) {
  const [open, setOpen] = useState(true)
  const [over, setOver] = useState(false)
  const moveChat = useProjects((s) => s.moveChat)
  const setSidebarOpen = useUi((s) => s.setSidebarOpen)
  return (
    <li
      className="project-group"
      data-over={over}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes(DRAG_TYPE)) {
          e.preventDefault()
          setOver(true)
        }
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault()
        setOver(false)
        const id = e.dataTransfer.getData(DRAG_TYPE)
        if (id) void moveChat(project.id, id)
      }}
    >
      <div className="project-head">
        <button type="button" className="icon-btn" aria-expanded={open} aria-label={`${open ? 'Collapse' : 'Expand'} ${project.name}`} onClick={() => setOpen((v) => !v)}>
          <Icon name={open ? 'chevronDown' : 'chevronRight'} size={16} />
        </button>
        <NavLink to={`/projects/${project.id}`} className="project-link" onClick={() => setSidebarOpen(false)}>
          <Icon name="folder" size={16} />
          <span className="chat-title">{project.name}</span>
        </NavLink>
      </div>
      {open && (
        <ul className="chat-list nested">
          {chats.length === 0 && <li className="sidebar-hint">Drop chats here</li>}
          {chats.map((c) => <ChatRow key={c.id} chat={c} projects={projects} />)}
        </ul>
      )}
    </li>
  )
}

export function Sidebar() {
  const chats = useChats((s) => s.chats)
  const status = useChats((s) => s.status)
  const loadChats = useChats((s) => s.load)
  const projects = useProjects((s) => s.projects)
  const loadProjects = useProjects((s) => s.load)
  const removeFromProject = useProjects((s) => s.removeChat)
  const open = useUi((s) => s.sidebarOpen)
  const setSidebarOpen = useUi((s) => s.setSidebarOpen)
  const setPalette = useUi((s) => s.setPaletteOpen)
  const defaultMode = useSettings((s) => s.generation.defaultMode)
  const go = useNavigate()
  const [rootOver, setRootOver] = useState(false)
  const profileName = useCustomization((s) => s.profile.display_name)
  const avatar = useCustomization((s) => s.avatar)

  useEffect(() => {
    void loadChats()
    void loadProjects()
  }, [loadChats, loadProjects])

  const loose = useMemo(() => chats.filter((c) => !c.projectId), [chats])
  const groups = useMemo(() => groupChatsByDate(loose), [loose])
  const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform)

  return (
    <>
      <div className="scrim sidebar-scrim" data-open={open} onClick={() => setSidebarOpen(false)} aria-hidden="true" />
      <aside className="sidebar" data-open={open} aria-label="Sidebar">
        <div className="sidebar-head">
          <NavLink to="/" className="brand" onClick={() => setSidebarOpen(false)}>
            <img className="brand-mark brand-mark-light" src="/aira-mark.svg" alt="" />
            <img className="brand-mark brand-mark-dark" src="/aira-mark-dark.svg" alt="" />
            <span className="brand-wordmark">{APP_NAME}<small>{APP_DESCRIPTOR}</small></span>
          </NavLink>
          <button type="button" className="icon-btn sidebar-close" aria-label="Close sidebar" onClick={() => setSidebarOpen(false)}>
            <Icon name="close" />
          </button>
        </div>

        <div className="sidebar-actions">
          <button
            type="button"
            className="btn btn-primary new-chat"
            onClick={() => {
              setSidebarOpen(false)
              go('/', { state: { mode: defaultMode } })
            }}
          >
            <Icon name="plus" size={16} /> New chat
          </button>
          <button type="button" className="btn palette-trigger" onClick={() => setPalette(true)} aria-label="Search and commands">
            <Icon name="search" size={16} />
            <span className="palette-hint">{isMac ? '⌘K' : 'Ctrl K'}</span>
          </button>
        </div>

        <nav className="sidebar-nav" aria-label="Sections">
          <NavLink to="/projects" onClick={() => setSidebarOpen(false)}><Icon name="layers" size={18} /> Projects</NavLink>
          <NavLink to="/skills" onClick={() => setSidebarOpen(false)}><Icon name="bolt" size={18} /> Skills</NavLink>
          <NavLink to="/bots" onClick={() => setSidebarOpen(false)}><Icon name="bot" size={18} /> Chatbots</NavLink>
        </nav>

        <div
          className="sidebar-scroll"
          data-over={rootOver}
          onDragOver={(e) => {
            if (e.dataTransfer.types.includes(DRAG_TYPE)) {
              e.preventDefault()
              setRootOver(true)
            }
          }}
          onDragLeave={(e) => {
            if (e.currentTarget === e.target) setRootOver(false)
          }}
          onDrop={(e) => {
            setRootOver(false)
            const id = e.dataTransfer.getData(DRAG_TYPE)
            const chat = chats.find((c) => c.id === id)
            if (chat?.projectId) {
              e.preventDefault()
              void removeFromProject(chat.projectId, chat.id)
            }
          }}
        >
          {status === 'loading' && <SkeletonRows rows={6} />}
          {status === 'error' && (
            <p className="sidebar-hint">
              Could not load chats. <button type="button" className="link-btn" onClick={() => void loadChats(true)}>Retry</button>
            </p>
          )}

          {projects.length > 0 && (
            <section aria-label="Projects in sidebar">
              <h2 className="sidebar-heading">Projects</h2>
              <ul className="chat-list">
                {projects.map((p) => (
                  <ProjectGroup key={p.id} project={p} projects={projects} chats={chats.filter((c) => c.projectId === p.id)} />
                ))}
              </ul>
            </section>
          )}

          {status === 'ready' && loose.length === 0 && (
            <p className="sidebar-hint">{chats.length === 0 ? 'No chats yet. Start one above.' : 'No chats outside projects.'}</p>
          )}
          {groups.map((group) => (
            <section key={group.label} aria-label={group.label}>
              <h2 className="sidebar-heading">{group.label}</h2>
              <ul className="chat-list">
                {group.chats.map((c) => <ChatRow key={c.id} chat={c} projects={projects} />)}
              </ul>
            </section>
          ))}
        </div>

        <div className="sidebar-foot">
          {profileName && (
            <NavLink to="/settings" className="sidebar-profile" onClick={() => setSidebarOpen(false)}>
              {avatar
                ? <img src={avatar} alt="" className="sidebar-avatar" />
                : <span className="sidebar-avatar sidebar-avatar-empty" aria-hidden="true">{profileName.slice(0, 1).toUpperCase()}</span>}
              <span className="sidebar-name">{profileName}</span>
            </NavLink>
          )}
          <NavLink to="/settings" className="btn btn-quiet settings-btn" onClick={() => setSidebarOpen(false)}>
            <Icon name="sliders" size={18} /> Settings
          </NavLink>
        </div>
      </aside>
    </>
  )
}
