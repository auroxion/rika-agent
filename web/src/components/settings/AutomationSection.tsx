import { useState, type FormEvent } from 'react'
import { newId } from '../../lib/id'
import type { AutomationTask, MissedRunPolicy, ScheduleUnit, SchedulePrecision } from '../../lib/settings/schema'
import { useSettings } from '../../lib/store/settings'
import { ConfirmDialog } from '../common/ConfirmDialog'
import { EmptyState } from '../common/States'
import { Icon } from '../common/Icon'
import { Group, Notice, NumberField, Panel, Row, Select, Switch } from './controls'

const PRECISION: Array<{ value: SchedulePrecision; label: string }> = [
  { value: 'second', label: 'To the second' },
  { value: 'minute', label: 'To the minute' },
  { value: 'five_minutes', label: 'Within five minutes' },
  { value: 'hour', label: 'Within the hour' },
]

const PRECISION_HINT: Record<SchedulePrecision, string> = {
  second: 'Most exact, and the most load on the scheduler.',
  minute: 'A good balance for most tasks.',
  five_minutes: 'Tasks may start up to five minutes late. Cheaper to run.',
  hour: 'Tasks may start up to an hour late. Cheapest to run.',
}

const MISSED: Array<{ value: MissedRunPolicy; label: string }> = [
  { value: 'skip', label: 'Skip it' },
  { value: 'run_once', label: 'Run once when back' },
  { value: 'catch_up', label: 'Run every missed time' },
]

const UNITS: Array<{ value: ScheduleUnit; label: string }> = [
  { value: 'minutes', label: 'minutes' },
  { value: 'hours', label: 'hours' },
  { value: 'days', label: 'days' },
]

function TaskRow({ task }: { task: AutomationTask }) {
  const tools = useSettings((s) => s.tools)
  const patch = useSettings((s) => s.patch)
  const [open, setOpen] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const automation = tools.automation
  const update = (change: Partial<AutomationTask>) =>
    patch('tools', { ...tools, automation: { ...automation, tasks: automation.tasks.map((t) => (t.id === task.id ? { ...t, ...change } : t)) } })
  const every = `Every ${task.everyValue === 1 ? task.everyUnit.replace(/s$/, '') : `${task.everyValue} ${task.everyUnit}`}`

  return (
    <li className="provider" data-open={open}>
      <div className="provider-head provider-head-row">
        <button type="button" className="provider-toggle" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          <span className="provider-name">{task.name}</span>
          <span className="muted provider-meta">{every}</span>
          <Icon name="chevronDown" size={16} className="provider-chevron" />
        </button>
        <Switch label={`Run ${task.name}`} checked={task.enabled} onChange={(v) => update({ enabled: v })} />
      </div>
      {open && (
        <div className="provider-body">
          <div className="field">
            <label htmlFor={`task-name-${task.id}`}>Name</label>
            <input id={`task-name-${task.id}`} className="input" maxLength={80} value={task.name} onChange={(e) => update({ name: e.target.value })} />
          </div>
          <div className="field">
            <label htmlFor={`task-prompt-${task.id}`}>What to ask</label>
            <textarea id={`task-prompt-${task.id}`} className="textarea" rows={4} maxLength={4000} value={task.prompt} onChange={(e) => update({ prompt: e.target.value })} />
          </div>
          <div className="schedule">
            <span className="field-label">Repeat every</span>
            <NumberField label="Repeat every" min={1} max={365} value={task.everyValue} onChange={(v) => update({ everyValue: v ?? 1 })} />
            <Select label="Unit" value={task.everyUnit} options={UNITS} onChange={(v) => update({ everyUnit: v })} />
          </div>
          <div className="provider-foot">
            <button type="button" className="btn btn-sm btn-danger" onClick={() => setConfirm(true)}><Icon name="trash" size={14} /> Delete task</button>
          </div>
        </div>
      )}
      <ConfirmDialog open={confirm} title={`Delete ${task.name}?`} body="The schedule is removed. Past results stay in their chats." confirmLabel="Delete task" onCancel={() => setConfirm(false)} onConfirm={() => { setConfirm(false); patch('tools', { ...tools, automation: { ...automation, tasks: automation.tasks.filter((t) => t.id !== task.id) } }) }} />
    </li>
  )
}

function AddTask() {
  const tools = useSettings((s) => s.tools)
  const patch = useSettings((s) => s.patch)
  const [name, setName] = useState('')
  const [prompt, setPrompt] = useState('')
  const [value, setValue] = useState<number | null>(1)
  const [unit, setUnit] = useState<ScheduleUnit>('days')
  const full = tools.automation.tasks.length >= 50

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!name.trim() || !prompt.trim() || full) return
    patch('tools', { ...tools, automation: { ...tools.automation, tasks: [...tools.automation.tasks, { id: newId('task'), name: name.trim(), prompt: prompt.trim(), everyValue: value ?? 1, everyUnit: unit, enabled: true }] } })
    setName('')
    setPrompt('')
  }

  return (
    <form className="keyform" onSubmit={submit} noValidate>
      <div className="field">
        <label htmlFor="new-task-name">Name</label>
        <input id="new-task-name" className="input" maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="new-task-prompt">What to ask</label>
        <textarea id="new-task-prompt" className="textarea" rows={3} maxLength={4000} value={prompt} onChange={(e) => setPrompt(e.target.value)} />
      </div>
      <div className="schedule">
        <span className="field-label">Repeat every</span>
        <NumberField label="Repeat every" min={1} max={365} value={value} onChange={setValue} />
        <Select label="Unit" value={unit} options={UNITS} onChange={setUnit} />
      </div>
      <button type="submit" className="btn btn-primary" disabled={!name.trim() || !prompt.trim() || full}><Icon name="plus" size={16} /> Add task</button>
    </form>
  )
}

export function AutomationSection() {
  const a = useSettings((s) => s.tools.automation)
  const tools = useSettings((s) => s.tools)
  const patch = useSettings((s) => s.patch)
  const set = (change: Partial<typeof a>) => patch('tools', { ...tools, automation: { ...a, ...change } })
  return (
    <Panel title="Automation" intro="Tasks that run on a schedule, and loops that repeat until a goal is met.">
      <Notice>Scheduled tasks need a service that stays online. The local backend stores your tasks and settings but does not run them.</Notice>
      <Group title="Scheduler">
        <Row title="Run scheduled tasks" hint="Turning this off pauses every task without deleting any.">
          <Switch label="Run scheduled tasks" checked={a.enabled} onChange={(v) => set({ enabled: v })} />
        </Row>
        <Row title="Scheduling precision" hint={PRECISION_HINT[a.precision]} htmlFor="precision" disabled={!a.enabled}>
          <Select id="precision" label="Scheduling precision" disabled={!a.enabled} value={a.precision} options={PRECISION} onChange={(v) => set({ precision: v })} />
        </Row>
        <Row title="Runs at the same time" hint="Extra tasks wait their turn." disabled={!a.enabled}>
          <NumberField label="Runs at the same time" min={1} max={10} disabled={!a.enabled} value={a.maxConcurrent} onChange={(v) => set({ maxConcurrent: v ?? 2 })} />
        </Row>
        <Row title="If a run was missed" hint="For example when the scheduler was offline." htmlFor="missed" disabled={!a.enabled}>
          <Select id="missed" label="If a run was missed" disabled={!a.enabled} value={a.missedRuns} options={MISSED} onChange={(v) => set({ missedRuns: v })} />
        </Row>
      </Group>

      <Group title="Loops" hint="A loop asks the same question again with the last answer until it is done or hits a limit.">
        <Row title="Most repeats" hint="A loop stops after this many rounds." disabled={!a.enabled}>
          <NumberField label="Most repeats" min={1} max={100} disabled={!a.enabled} value={a.loopMaxIterations} onChange={(v) => set({ loopMaxIterations: v ?? 10 })} />
        </Row>
        <Row title="Pause between rounds" disabled={!a.enabled}>
          <NumberField label="Pause between rounds" min={0} max={3600} suffix="seconds" disabled={!a.enabled} value={a.loopDelaySec} onChange={(v) => set({ loopDelaySec: v ?? 0 })} />
        </Row>
      </Group>

      <Group title="Tasks">
        {a.tasks.length === 0
          ? <EmptyState icon="clock" title="No tasks yet" body="Add one below, for example a weekly summary of your project notes." />
          : <ul className="providers">{a.tasks.map((t) => <TaskRow key={t.id} task={t} />)}</ul>}
      </Group>
      <Group title="Add a task"><AddTask /></Group>
    </Panel>
  )
}
