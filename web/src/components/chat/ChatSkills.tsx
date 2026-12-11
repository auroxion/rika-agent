import { useCallback, useEffect, useMemo, useState } from 'react'
import { bridgeConfig } from '../../lib/bridge/config'
import { useChatSkills } from '../../lib/bridge/chatSkills'
import { useSkillsSwitch } from '../../lib/bridge/skillsSwitch'
import { useUi } from '../../lib/store/ui'
import { Icon } from '../common/Icon'

/**
 * The skills this chat has, and the reviewed way to add one.
 *
 * A chat turns skills on for itself; the bridge digest-checks each skill's
 * Markdown before use, so a skill that was edited behind its back is refused
 * rather than trusted. Drafting a skill is deterministic and local to the bridge:
 * it writes a template, nothing is saved until the text has been reviewed.
 */
export function ChatSkills({ chatId }: { chatId: string }) {
  const config = useMemo(() => bridgeConfig(), [])
  const { enabled: skillsOn } = useSkillsSwitch()
  const load = useChatSkills((s) => s.load)
  const activate = useChatSkills((s) => s.activate)
  const deactivate = useChatSkills((s) => s.deactivate)
  const draft = useChatSkills((s) => s.draft)
  const editDraft = useChatSkills((s) => s.editDraft)
  const saveDraft = useChatSkills((s) => s.saveDraft)
  const discardDraft = useChatSkills((s) => s.discardDraft)
  const skills = useChatSkills((s) => s.skills)
  const loading = useChatSkills((s) => s.loading)
  const busy = useChatSkills((s) => s.busy)
  const error = useChatSkills((s) => s.error)
  const drafting = useChatSkills((s) => s.drafting)
  const draftSkillId = useChatSkills((s) => s.draftSkillId)
  const draftMarkdown = useChatSkills((s) => s.draftMarkdown)
  const toast = useUi((s) => s.toast)
  const [goal, setGoal] = useState('')

  useEffect(() => {
    if (config) void load(chatId)
  }, [chatId, config, load])

  const generate = useCallback(async () => {
    if (!goal.trim()) return
    if (await draft(chatId, goal)) toast('Template drafted. Review it before saving.')
  }, [chatId, draft, goal, toast])

  const save = useCallback(async () => {
    if (await saveDraft(chatId)) {
      setGoal('')
      toast('Reviewed skill saved. Activate it when you want it in this chat.')
    }
  }, [chatId, saveDraft, toast])

  if (!config) return null

  // The switch is the runtime's, so a chat that lists active skills while the model
  // is handed none would be the same lie the settings hint used to tell.
  if (!skillsOn) {
    return (
      <>
        <h3 className="inspector-sub">Skills in this chat</h3>
        <p className="muted desc">
          Skills are switched off in settings, so none of them reach this chat. Turn them on in Settings, Skills, to
          activate one here.
        </p>
      </>
    )
  }

  const active = skills.filter((skill) => skill.active).length

  return (
    <>
      <h3 className="inspector-sub">Skills in this chat</h3>
      {loading && skills.length === 0 && <p className="muted desc">Reading this chat’s skills…</p>}
      {!loading && skills.length === 0 && !error && (
        <p className="muted desc">No skills are installed here yet. Draft one below, or add one on the Skills page.</p>
      )}
      {skills.length > 0 && (
        <>
          <p className="muted desc">
            {active === 0 ? 'No skill is active here, so none of them reach a message.' : `${active} of ${skills.length} active in this chat.`}
          </p>
          <ul className="skill-list">
            {skills.map((skill) => (
              <li key={skill.id} className="skill-row" data-active={skill.active ? 'true' : undefined}>
                <span className="skill-text">
                  <span className="skill-name">{skill.name}</span>
                  <span className="skill-desc muted">{skill.description}</span>
                </span>
                <button
                  type="button"
                  className={skill.active ? 'btn btn-sm' : 'btn btn-sm primary'}
                  disabled={busy === skill.id}
                  onClick={() => void (skill.active ? deactivate(chatId, skill.id) : activate(chatId, skill.id))}
                >
                  {skill.active ? 'Deactivate' : 'Activate'}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      <h3 className="inspector-sub">Draft a skill</h3>
      <p className="muted desc">
        Describe the workflow. The bridge writes a Markdown template; nothing is saved until you have read it.
      </p>
      <div className="skill-draft-goal">
        <label className="sr-only" htmlFor="skill-goal">Workflow to turn into a skill</label>
        <input
          id="skill-goal"
          className="input"
          placeholder="e.g. review a pull request for missing tests"
          value={goal}
          onChange={(event) => setGoal(event.target.value)}
          onKeyDown={(event) => { if (event.key === 'Enter') void generate() }}
        />
        <button type="button" className="btn btn-sm" disabled={drafting || !goal.trim()} onClick={() => void generate()}>
          <Icon name="flask" size={14} /> {drafting ? 'Drafting…' : 'Draft template'}
        </button>
      </div>

      {draftSkillId && (
        <>
          <label className="sr-only" htmlFor="skill-draft">Reviewed skill template</label>
          <textarea
            id="skill-draft"
            className="textarea mono skill-draft"
            value={draftMarkdown}
            spellCheck={false}
            onChange={(event) => editDraft(event.target.value)}
          />
          <div className="skill-draft-actions">
            <button type="button" className="btn btn-sm" onClick={discardDraft}>Discard</button>
            <button type="button" className="btn btn-sm primary" disabled={busy === draftSkillId || !draftMarkdown.trim()} onClick={() => void save()}>
              <Icon name="check" size={14} /> Save reviewed skill
            </button>
          </div>
        </>
      )}
      {error && <p className="field-error">{error}</p>}
    </>
  )
}
