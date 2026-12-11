import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { useSettings } from '../../lib/store/settings'
import { useSkills } from '../../lib/store/skills'
import { reportError } from '../../lib/store/ui'
import { Group, Panel, Row, Switch } from './controls'

/**
 * The skills the runtime offers, and one local switch: turning the @ menu off
 * only hides what this app can pick, so the hint says exactly that.
 */
interface SkillCapability {
  id: string
  title: string
  skills: string[]
  description: string
  python_modules: string[]
  commands: string[]
  installable: boolean
}

/**
 * The optional runtime capabilities a skill may need, and whether they can be
 * installed safely. The bridge lists them and nothing showed them, so a skill
 * that silently needs a module looked the same as one that needs nothing.
 */
function SkillCapabilities() {
  const [items, setItems] = useState<SkillCapability[] | null>(null)
  useEffect(() => {
    const config = bridgeConfig()
    if (!config) return
    let live = true
    bridgeFetch<{ capabilities: SkillCapability[] }>(config, '/api/skill-capabilities')
      .then((body) => { if (live) setItems(body.capabilities ?? []) })
      .catch(() => { if (live) setItems([]) })
    return () => { live = false }
  }, [])
  if (!items || items.length === 0) return null
  return (
    <Group title="Optional capabilities">
      <ul className="plainlist">
        {items.map((item) => (
          <li key={item.id} className="setting-row">
            <div className="setting-text">
              <p className="setting-title">{item.title}</p>
              <p className="setting-hint desc">{item.description}</p>
              {item.skills.length > 0 && (
                <p className="setting-hint mono">needed by {item.skills.join(', ')}</p>
              )}
            </div>
            <div className="setting-control">
              <span className="tool-meta muted">{item.installable ? 'installable' : 'built in'}</span>
            </div>
          </li>
        ))}
      </ul>
    </Group>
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
      <SkillCapabilities />
    </Panel>
  )
}
