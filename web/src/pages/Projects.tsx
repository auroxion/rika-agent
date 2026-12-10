import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { EmptyState, ErrorState, SkeletonRows } from '../components/common/States'
import { Icon } from '../components/common/Icon'
import { TopBar } from '../components/shell/TopBar'
import { ApiError } from '../lib/api'
import { formatRelative, plural } from '../lib/format'
import { useLenis } from '../lib/hooks/useLenis'
import { useProjects } from '../lib/store/projects'
import { reportError } from '../lib/store/ui'

export function ProjectsPage() {
  const projects = useProjects((s) => s.projects)
  const status = useProjects((s) => s.status)
  const error = useProjects((s) => s.error)
  const load = useProjects((s) => s.load)
  const create = useProjects((s) => s.create)
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const [creating, setCreating] = useState(params.get('new') === '1')
  const [name, setName] = useState('')
  const [fieldError, setFieldError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const scroll = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  useLenis(scroll, inner)

  useEffect(() => void load(), [load])

  const closeForm = () => {
    setCreating(false)
    setName('')
    setFieldError(null)
    if (params.has('new')) setParams({}, { replace: true })
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    setFieldError(null)
    try {
      const project = await create(name)
      closeForm()
      navigate(`/projects/${project.id}`)
    } catch (err) {
      if (err instanceof ApiError && err.fields?.name) setFieldError(err.fields.name)
      else reportError(err)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="page">
      <TopBar title={<h1 className="page-title">Projects</h1>}>
        {!creating && (
          <button type="button" className="btn btn-primary btn-sm" onClick={() => setCreating(true)}>
            <Icon name="plus" size={16} /> New project
          </button>
        )}
      </TopBar>
      <div className="page-scroll" ref={scroll}>
        <div className="page-col" ref={inner}>
          <p className="page-lede desc">A project groups chats under one memory file and one instruction file. Every chat inside shares that memory.</p>

          {creating && (
            <form className="inline-form" onSubmit={submit} noValidate>
              <div className="field">
                <label htmlFor="project-name">Project name</label>
                <input id="project-name" className="input" value={name} maxLength={60} autoFocus onChange={(e) => setName(e.target.value)} aria-invalid={Boolean(fieldError)} aria-describedby={fieldError ? 'project-name-error' : undefined} />
                {fieldError && <p id="project-name-error" className="field-error">{fieldError}</p>}
              </div>
              <div className="form-actions">
                <button type="button" className="btn" onClick={closeForm}>Cancel</button>
                <button type="submit" className="btn btn-primary" disabled={saving || name.trim().length < 2}>{saving ? 'Creating' : 'Create project'}</button>
              </div>
            </form>
          )}

          {status === 'loading' && <SkeletonRows rows={3} widths={['100%']} />}
          {status === 'error' && <ErrorState message={error ?? 'Could not load projects.'} onRetry={() => void load(true)} />}
          {status === 'ready' && projects.length === 0 && !creating && (
            <EmptyState
              icon="layers"
              title="No projects yet"
              body="Create one to give related chats a shared memory and standing instructions."
              action={<button type="button" className="btn btn-primary" onClick={() => setCreating(true)}><Icon name="plus" size={16} /> New project</button>}
            />
          )}

          {projects.length > 0 && (
            <ul className="rows">
              {projects.map((p) => (
                <li key={p.id}>
                  <Link to={`/projects/${p.id}`} className="row-link">
                    <span className="row-main">
                      <span className="row-title">{p.name}</span>
                      <span className="row-sub muted">
                        {plural(p.chatIds.length, 'chat')} · {plural(p.folders.length, 'folder')} · memory {p.memory.trim() ? `${p.memory.split('\n').filter((l) => l.startsWith('- ')).length} entries` : 'empty'}
                      </span>
                    </span>
                    <span className="row-meta muted">{formatRelative(p.updatedAt)}</span>
                    <Icon name="chevronRight" size={16} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  )
}
