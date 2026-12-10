import { useEffect, useMemo } from 'react'
import { bridgeConfig } from '../../lib/bridge/config'
import { DECISION_LABEL, DECISIONS, useToolPolicy, type Decision } from '../../lib/bridge/toolPolicy'
import { Icon } from '../common/Icon'

/**
 * What this chat's agent may do, and what it may use to do it.
 *
 * "Ask first" is the interesting setting: the run pauses on one approval card per
 * category instead of refusing, and allowing the card writes the category back to
 * Allow here. So this panel and the card are the same permission, seen twice.
 */
/** One line, and only the parts that are true. */
function summary(asked: number, denied: number): string {
  if (asked === 0 && denied === 0) return 'Every category is allowed in this chat.'
  const parts: string[] = []
  if (asked > 0) parts.push(asked === 1 ? '1 category asks first' : `${asked} categories ask first`)
  if (denied > 0) parts.push(denied === 1 ? '1 is never allowed' : `${denied} are never allowed`)
  return `${parts.join(', ')} in this chat.`
}

export function ChatToolPolicy({ chatId }: { chatId: string }) {
  const config = useMemo(() => bridgeConfig(), [])
  const load = useToolPolicy((s) => s.load)
  const decide = useToolPolicy((s) => s.decide)
  const categories = useToolPolicy((s) => s.categories)
  const policy = useToolPolicy((s) => s.policy)
  const tools = useToolPolicy((s) => s.tools)
  const loading = useToolPolicy((s) => s.loading)
  const saving = useToolPolicy((s) => s.saving)
  const error = useToolPolicy((s) => s.error)

  useEffect(() => {
    if (config) void load(chatId)
  }, [chatId, config, load])

  if (!config) return null

  const asked = categories.filter((category) => policy[category] === 'ask').length
  const denied = categories.filter((category) => policy[category] === 'deny').length

  return (
    <>
      <h3 className="inspector-sub">Tool permissions</h3>
      {loading && categories.length === 0 && <p className="muted desc">Reading this chat’s permissions…</p>}
      {!loading && categories.length === 0 && !error && (
        <p className="muted desc">The bridge registered no tool categories.</p>
      )}
      {categories.length > 0 && (
        <>
          <p className="muted desc">{summary(asked, denied)}</p>
          <ul className="policy-list">
            {categories.map((category) => {
              const current = (policy[category] ?? 'allow') as Decision
              const tools_ = tools.filter((tool) => tool.category === category)
              return (
                <li key={category} className="policy-row" data-decision={current}>
                  <span className="policy-name">
                    {category}
                    {tools_.length > 0 && <span className="policy-count muted">{tools_.length} {tools_.length === 1 ? 'tool' : 'tools'}</span>}
                  </span>
                  <span className="policy-choice" role="group" aria-label={`${category} tools`}>
                    {DECISIONS.map((decision) => (
                      <button
                        key={decision}
                        type="button"
                        className="policy-option"
                        aria-pressed={current === decision}
                        disabled={saving === category}
                        onClick={() => current === decision ? undefined : void decide(chatId, category, decision)}
                      >
                        {DECISION_LABEL[decision]}
                      </button>
                    ))}
                  </span>
                </li>
              )
            })}
          </ul>
        </>
      )}

      {tools.length > 0 && (
        <>
          <h3 className="inspector-sub">Registered tools</h3>
          <ul className="tool-registry">
            {tools.map((tool) => (
              <li key={tool.name} className="tool-row" data-mutates={tool.mutates ? 'true' : undefined}>
                <span className="tool-name mono">{tool.name}</span>
                <span className="tool-meta muted">
                  {tool.category} · {tool.timeout_seconds}s · {tool.mutates ? 'writes' : 'read-only'} · {tool.approval}
                </span>
                {tool.mutates && <span className="tool-flag" title="This tool changes state"><Icon name="alert" size={13} /></span>}
              </li>
            ))}
          </ul>
        </>
      )}
      {error && <p className="field-error">{error}</p>}
    </>
  )
}
