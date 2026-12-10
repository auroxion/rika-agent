import { type FormEvent, useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { EmptyState } from '../common/States'
import { Group, Notice, Panel, Row } from './controls'

interface ScheduledTask {
  task_id: string
  name: string
  interval_seconds: number
  state: string
  next_run_at: string
  chat_id: string
  prompt: string
}

interface ChatSummary {
  id: string
  title: string
}

interface Job {
  operation_id: string
  operation_type: string
  state: string
  state_label: string
  attempt_count: number
  chat_id: string
  next_attempt_at: string
  updated_at: string
}

interface JobsBody {
  background_work_enabled: boolean
  jobs: Job[]
}

const PRESETS: Array<{ label: string; seconds: number }> = [
  { label: 'Hourly', seconds: 3600 },
  { label: 'Every 6 hours', seconds: 21_600 },
  { label: 'Daily', seconds: 86_400 },
  { label: 'Weekly', seconds: 604_800 },
]

function humanInterval(seconds: number): string {
  if (seconds % 604_800 === 0) return `${seconds / 604_800}w`
  if (seconds % 86_400 === 0) return `${seconds / 86_400}d`
  if (seconds % 3600 === 0) return `${seconds / 3600}h`
  if (seconds % 60 === 0) return `${seconds / 60}m`
  return `${seconds}s`
}

function when(value: string): string {
  const parsed = Date.parse(value)
  if (!Number.isFinite(parsed)) return value
  return new Date(parsed).toLocaleString()
}

/**
 * Scheduled work as the bridge actually runs it: one prompt against one chat on
 * a fixed interval, plus the durable background jobs and their retries. The local
 * automation form promised second-level precision and catch-up policies the
 * bridge scheduler has no concept of, so it is replaced here.
 */
export function BridgeAutomationSection() {
  // Memoised: a fresh object every render would rebuild every callback below
  // and re-run its effect, which turned these panels into a request loop.
  const config = useMemo(() => bridgeConfig(), [])
  const [tasks, setTasks] = useState<ScheduledTask[] | null>(null)
  const [chats, setChats] = useState<ChatSummary[]>([])
  const [jobs, setJobs] = useState<JobsBody | null>(null)
  const [error, setError] = useState<string | undefined>()
  const [notice, setNotice] = useState<string | undefined>()
  const [busy, setBusy] = useState(false)
  const [chatId, setChatId] = useState('')
  const [name, setName] = useState('')
  const [prompt, setPrompt] = useState('')
  const [interval, setInterval] = useState(PRESETS[2].seconds)

  const load = useCallback(async () => {
    if (!config) return
    setError(undefined)
    try {
      const [taskBody, chatBody, jobBody] = await Promise.all([
        bridgeFetch<{ tasks: ScheduledTask[] }>(config, '/api/scheduled-tasks'),
        bridgeFetch<{ conversations: Array<{ id: string; title: string }> }>(config, '/api/conversations'),
        bridgeFetch<JobsBody>(config, '/api/jobs'),
      ])
      setTasks(taskBody.tasks)
      setChats(chatBody.conversations.map((item) => ({ id: item.id, title: item.title })))
      setJobs(jobBody)
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'Could not read schedules from the bridge.')
    }
  }, [config])

  useEffect(() => {
    void load()
  }, [load])

  if (!config) return null

  const create = async (event: FormEvent) => {
    event.preventDefault()
    if (!config) return
    if (!chatId || !prompt.trim()) {
      setError('Pick a chat and write the prompt to run.')
      return
    }
    setBusy(true)
    setError(undefined)
    setNotice(undefined)
    try {
      await bridgeFetch<{ task: ScheduledTask }>(config, '/api/scheduled-tasks', {
        method: 'POST',
        body: JSON.stringify({
          chat_id: chatId,
          name: name.trim() || 'Scheduled chat run',
          prompt: prompt.trim(),
          interval_seconds: interval,
        }),
      })
      setPrompt('')
      setName('')
      setNotice('Scheduled task created and enabled.')
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that schedule.')
    } finally {
      setBusy(false)
    }
  }

  const toggle = async (task: ScheduledTask) => {
    if (!config) return
    setBusy(true)
    setError(undefined)
    const paused = task.state.toLowerCase() === 'paused'
    try {
      await bridgeFetch<unknown>(config, `/api/scheduled-tasks/${encodeURIComponent(task.task_id)}/${paused ? 'enable' : 'pause'}`, {
        method: 'POST',
      })
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that change.')
    } finally {
      setBusy(false)
    }
  }

  const remove = async (task: ScheduledTask) => {
    if (!config) return
    setBusy(true)
    setError(undefined)
    try {
      await bridgeFetch<unknown>(config, `/api/scheduled-tasks/${encodeURIComponent(task.task_id)}`, { method: 'DELETE' })
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused to delete that task.')
    } finally {
      setBusy(false)
    }
  }

  const retry = async (job: Job) => {
    if (!config) return
    setBusy(true)
    setError(undefined)
    try {
      await bridgeFetch<unknown>(config, `/api/jobs/${encodeURIComponent(job.operation_id)}/retry`, { method: 'POST' })
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that retry.')
    } finally {
      setBusy(false)
    }
  }

  const cancel = async (job: Job) => {
    if (!config) return
    setBusy(true)
    setError(undefined)
    try {
      await bridgeFetch<unknown>(config, `/api/jobs/${encodeURIComponent(job.operation_id)}/cancel`, { method: 'POST' })
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that cancel.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="stack">
      {error && <Notice tone="warn">{error}</Notice>}
      {notice && <Notice>{notice}</Notice>}

      <Panel title="Scheduled tasks" intro="One prompt against one chat, on a fixed interval. The bridge runs these while it is running.">
        {tasks === null ? (
          <p className="field-hint">Loading schedules…</p>
        ) : tasks.length === 0 ? (
          <EmptyState title="Nothing scheduled" body="Add one below and it starts enabled." />
        ) : (
          <div className="stack">
            {tasks.map((task) => (
              <Group key={task.task_id}>
                <Row
                  title={task.name}
                  hint={`${humanInterval(task.interval_seconds)} · ${chats.find((chat) => chat.id === task.chat_id)?.title ?? task.chat_id} · next ${when(task.next_run_at)} · ${task.state}`}
                >
                  <button type="button" className="btn btn-sm" onClick={() => void toggle(task)} disabled={busy}>
                    {task.state.toLowerCase() === 'paused' ? 'Enable' : 'Pause'}
                  </button>
                  <button type="button" className="btn btn-sm btn-danger" onClick={() => void remove(task)} disabled={busy}>
                    Delete
                  </button>
                </Row>
              </Group>
            ))}
          </div>
        )}
      </Panel>

      <Panel title="Add a schedule" intro="Tasks are created enabled. The prompt is sent to the chosen chat on every run.">
        <form className="stack" onSubmit={create}>
          <div className="field">
            <label htmlFor="bridge-schedule-chat">Chat</label>
            <select id="bridge-schedule-chat" className="select" value={chatId} onChange={(event) => setChatId(event.target.value)}>
              <option value="">Choose a chat</option>
              {chats.map((chat) => (
                <option key={chat.id} value={chat.id}>
                  {chat.title}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="bridge-schedule-name">Name</label>
            <input id="bridge-schedule-name" value={name} onChange={(event) => setName(event.target.value)} placeholder="Morning check" />
          </div>
          <div className="field">
            <label htmlFor="bridge-schedule-interval">Interval</label>
            <select
              id="bridge-schedule-interval"
              className="select"
              value={String(interval)}
              onChange={(event) => setInterval(Number(event.target.value))}
            >
              {PRESETS.map((preset) => (
                <option key={preset.seconds} value={String(preset.seconds)}>
                  {preset.label}
                </option>
              ))}
            </select>
            <span className="field-hint">The bridge schedules by interval only; one minute is the minimum.</span>
          </div>
          <div className="field">
            <label htmlFor="bridge-schedule-prompt">Prompt</label>
            <textarea
              id="bridge-schedule-prompt"
              rows={3}
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              placeholder="Summarise anything new since the last run."
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? 'Saving…' : 'Create schedule'}
          </button>
        </form>
      </Panel>

      <Panel
        title="Background jobs"
        intro={
          jobs && !jobs.background_work_enabled
            ? 'Background work is off in backend.toml, so nothing is queued here.'
            : 'Retries the bridge is holding for work that did not finish on the first attempt.'
        }
      >
        {jobs === null ? (
          <p className="field-hint">Loading jobs…</p>
        ) : jobs.jobs.length === 0 ? (
          <EmptyState title="No jobs" body="Nothing is queued or waiting to retry." />
        ) : (
          <div className="stack">
            {jobs.jobs.map((job) => (
              <Group key={job.operation_id}>
                <Row title={`${job.operation_type} · ${job.state_label}`} hint={`${job.attempt_count} attempt${job.attempt_count === 1 ? '' : 's'} · next ${when(job.next_attempt_at)}`}>
                  <button type="button" className="btn btn-sm" onClick={() => void retry(job)} disabled={busy}>
                    Retry
                  </button>
                  <button type="button" className="btn btn-sm btn-danger" onClick={() => void cancel(job)} disabled={busy}>
                    Cancel
                  </button>
                </Row>
              </Group>
            ))}
          </div>
        )}
      </Panel>
    </div>
  )
}
