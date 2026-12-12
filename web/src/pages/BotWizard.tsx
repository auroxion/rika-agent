import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Icon } from '../components/common/Icon'
import { ApiError, api } from '../lib/api'
import type { BotMemoryMode, TelegramBot, TelegramBotPreview } from '../lib/api/types'
import { parseOwnerIds } from '../lib/telegram/ownerIds'
import { useBots } from '../lib/store/bots'
import { useSkills } from '../lib/store/skills'
import { reportError, useUi } from '../lib/store/ui'

/**
 * Adding a bot is a short conversation, not a form.
 *
 * A bot is this same Aira behind another door, so the only things that are
 * actually a choice are what it is for, what it should know that this Aira is
 * not told, which skills stay switched on, and whether it keeps a memory of its
 * own. Everything else has an answer that is right for most people, and the one
 * field nobody can answer from memory (the handle) is read from Telegram instead
 * of asked for.
 */

interface Starter {
  id: string
  label: string
  name: string
  prompt: string
}

const STARTERS: Starter[] = [
  {
    id: 'second-me',
    label: 'A second me',
    name: 'Aira',
    prompt:
      'You are my assistant in a chat app. Keep answers to a few lines, and say so when something needs a decision from me.',
  },
  {
    id: 'study',
    label: 'Study',
    name: 'Study',
    prompt:
      'Help me study. Explain in short steps, then ask me one question to check I followed it.',
  },
  {
    id: 'code',
    label: 'Code',
    name: 'Code',
    prompt: 'Help with code. Show the smallest change that works, then how to run it.',
  },
  {
    id: 'reminders',
    label: 'Reminders',
    name: 'Reminders',
    prompt:
      'Keep track of what I ask you to remember, and bring it back when I ask. Answer in one line.',
  },
  {
    id: 'writing',
    label: 'Writing',
    name: 'Writing',
    prompt: 'Help me write. Match my voice, cut what does not earn its place, and keep drafts short.',
  },
  { id: 'nothing', label: 'Nothing in mind', name: '', prompt: '' },
]

const STEPS = ['What it is for', 'What it should know', 'What it can do', 'Its memory', 'Put it on Telegram']

export const MEMORY_CHOICES: Array<{ mode: BotMemoryMode; title: string; body: string }> = [
  {
    mode: 'shared',
    title: "Shares Aira's memory",
    body: 'It remembers what you tell Aira here, and what you tell it turns up here too. Right when the bot is only you, somewhere else.',
  },
  {
    mode: 'independent',
    title: 'Keeps its own memory',
    body: 'It cannot read your chats or notes here, and Aira here cannot read what it learns. Right when other people talk to it, or you want the two kept apart.',
  },
]

interface WizardFields {
  starter: string
  name: string
  prompt: string
  skillIds: string[]
  memoryMode: BotMemoryMode
  token: string
  ownerIds: string
}

export function BotWizard({ onCreated, onCancel }: { onCreated?: (bot: TelegramBot) => void; onCancel?: () => void }) {
  const create = useBots((s) => s.create)
  const skills = useSkills((s) => s.skills)
  const loadSkills = useSkills((s) => s.load)
  const toast = useUi((s) => s.toast)
  const [step, setStep] = useState(0)
  const [fields, setFields] = useState<WizardFields>({
    starter: 'second-me',
    name: STARTERS[0]!.name,
    prompt: STARTERS[0]!.prompt,
    skillIds: [],
    memoryMode: 'shared',
    token: '',
    ownerIds: '',
  })
  const [preview, setPreview] = useState<TelegramBotPreview | null>(null)
  const [checking, setChecking] = useState(false)
  const [creating, setCreating] = useState(false)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const set = <K extends keyof WizardFields>(key: K, value: WizardFields[K]) =>
    setFields((f) => ({ ...f, [key]: value }))
  const enabledSkills = skills.filter((s) => s.enabled)

  useEffect(() => void loadSkills(), [loadSkills])

  /** A starter fills the name and the instructions, so no step arrives empty. */
  const pickStarter = (starter: Starter) => {
    setFields((f) => ({
      ...f,
      starter: starter.id,
      name: starter.name || f.name,
      prompt: starter.prompt,
    }))
  }

  /** Ask Telegram whose token this is, so the handle never has to be typed. */
  const lookUp = async (token: string): Promise<TelegramBotPreview | null> => {
    const trimmed = token.trim()
    if (!trimmed) return null
    setChecking(true)
    setErrors((e) => ({ ...e, token: '' }))
    try {
      const found = await api.bots.preview(trimmed)
      setPreview(found)
      setFields((f) => ({ ...f, name: f.name.trim() ? f.name : found.name }))
      return found
    } catch (err) {
      setPreview(null)
      setErrors((e) => ({
        ...e,
        token:
          err instanceof ApiError
            ? err.message
            : 'Telegram could not be reached. Check the connection and try again.',
      }))
      return null
    } finally {
      setChecking(false)
    }
  }

  const finish = async () => {
    setErrors({})
    const owners = parseOwnerIds(fields.ownerIds)
    if (owners.invalid.length > 0) {
      setErrors({ ownerIds: `These are not Telegram user ids: ${owners.invalid.join(', ')}` })
      setStep(4)
      return
    }
    if (!fields.token.trim()) {
      setErrors({ token: 'A bot needs the token BotFather gave you.' })
      setStep(4)
      return
    }
    setCreating(true)
    try {
      const known = preview ?? (await lookUp(fields.token))
      if (!known) return
      const created = await create({
        name: fields.name.trim() || known.name || known.username,
        username: known.username,
        token: fields.token.trim(),
        prompt: fields.prompt.trim(),
        skillIds: fields.skillIds,
        ownerIds: owners.ids.map(String),
        memoryMode: fields.memoryMode,
      })
      toast(`${created.name} is on Telegram. Say hello to it.`)
      onCreated?.(created)
    } catch (err) {
      if (err instanceof ApiError && err.fields) setErrors(err.fields)
      else reportError(err)
    } finally {
      setCreating(false)
    }
  }

  const next = () => setStep((s) => Math.min(STEPS.length - 1, s + 1))
  const back = () => setStep((s) => Math.max(0, s - 1))
  const last = step === STEPS.length - 1

  return (
    <div className="wizard">
      <ol className="wizard-rail" aria-label="Steps">
        {STEPS.map((title, index) => (
          <li key={title} data-state={index === step ? 'current' : index < step ? 'done' : 'todo'}>
            <button type="button" onClick={() => setStep(index)} aria-current={index === step ? 'step' : undefined}>
              <span className="wizard-dot" aria-hidden="true">{index < step ? <Icon name="check" size={12} /> : index + 1}</span>
              <span>{title}</span>
            </button>
          </li>
        ))}
      </ol>

      <div className="wizard-body">
        {step === 0 && (
          <section className="wizard-step" aria-labelledby="wizard-for">
            <h2 id="wizard-for" className="wizard-title">What is it for?</h2>
            <p className="desc muted">A bot is this same Aira, reached somewhere else. Start from what you have in mind and give it a name.</p>
            <div className="wizard-chips" role="group" aria-label="Starting point">
              {STARTERS.map((starter) => (
                <button
                  key={starter.id}
                  type="button"
                  className="wizard-chip"
                  aria-pressed={fields.starter === starter.id}
                  onClick={() => pickStarter(starter)}
                >
                  {starter.label}
                </button>
              ))}
            </div>
            <div className="field">
              <label htmlFor="wizard-name">What should it be called?</label>
              <input
                id="wizard-name"
                className="input"
                value={fields.name}
                maxLength={64}
                placeholder="Aira"
                onChange={(e) => set('name', e.target.value)}
              />
              <p className="field-hint">The name you see in the list here. Telegram has its own name for it, and Aira reads that one for you.</p>
            </div>
          </section>
        )}

        {step === 1 && (
          <section className="wizard-step" aria-labelledby="wizard-know">
            <h2 id="wizard-know" className="wizard-title">What should it know?</h2>
            <p className="desc muted">This is added to Aira's own instructions for this bot only. Who it talks to, how it should sound, anything it should keep in mind.</p>
            <div className="field">
              <label htmlFor="wizard-prompt" className="sr-only">What it should know</label>
              <textarea
                id="wizard-prompt"
                className="textarea"
                rows={7}
                maxLength={4000}
                value={fields.prompt}
                placeholder="Answer in a few lines. I am usually on my phone."
                onChange={(e) => set('prompt', e.target.value)}
              />
              <p className="field-hint">Leave it empty and the bot answers exactly as Aira does here.</p>
            </div>
          </section>
        )}

        {step === 2 && (
          <section className="wizard-step" aria-labelledby="wizard-can">
            <h2 id="wizard-can" className="wizard-title">What can it do?</h2>
            <p className="desc muted">It has every tool and every skill Aira has. Pick any skills to keep switched on from the first message, so it does not have to reach for them.</p>
            {enabledSkills.length === 0 ? (
              <p className="muted desc">No skills are enabled. <Link to="/skills">Manage skills</Link></p>
            ) : (
              <div className="skill-picks">
                {enabledSkills.map((skill) => (
                  <label key={skill.id} className="check">
                    <input
                      type="checkbox"
                      checked={fields.skillIds.includes(skill.id)}
                      onChange={(e) =>
                        set(
                          'skillIds',
                          e.target.checked
                            ? [...fields.skillIds, skill.id]
                            : fields.skillIds.filter((id) => id !== skill.id),
                        )
                      }
                    />
                    <span>
                      <span className="mono">@{skill.trigger}</span> {skill.name}
                    </span>
                  </label>
                ))}
              </div>
            )}
            {fields.skillIds.length === 0 && <p className="field-hint">Nothing extra is switched on. That is what most bots want.</p>}
          </section>
        )}

        {step === 3 && (
          <section className="wizard-step" aria-labelledby="wizard-memory">
            <h2 id="wizard-memory" className="wizard-title">Its memory</h2>
            <p className="desc muted">Aira here remembers what you tell it. The question is whether this bot reads that, and whether it can add to it.</p>
            <div className="wizard-choices">
              {MEMORY_CHOICES.map((choice) => (
                <label key={choice.mode} className="choice-card" data-selected={fields.memoryMode === choice.mode}>
                  <input
                    type="radio"
                    name="wizard-memory"
                    value={choice.mode}
                    checked={fields.memoryMode === choice.mode}
                    onChange={() => set('memoryMode', choice.mode)}
                  />
                  <span className="choice-title">
                    <Icon name="memory" size={15} /> {choice.title}
                  </span>
                  <span className="choice-body muted">{choice.body}</span>
                </label>
              ))}
            </div>
          </section>
        )}

        {step === 4 && (
          <section className="wizard-step" aria-labelledby="wizard-telegram">
            <h2 id="wizard-telegram" className="wizard-title">Put it on Telegram</h2>
            <p className="desc muted">
              In Telegram, message <span className="mono">@BotFather</span>: send <span className="mono">/newbot</span>, pick a name and a
              handle, then copy the line it replies with and paste it here.
            </p>
            <div className="field">
              <label htmlFor="wizard-token">Bot token</label>
              <input
                id="wizard-token"
                className="input mono"
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={fields.token}
                placeholder="123456789:AA…"
                aria-invalid={Boolean(errors.token)}
                onChange={(e) => {
                  set('token', e.target.value)
                  setPreview(null)
                }}
                onBlur={() => {
                  if (fields.token.trim() && !preview) void lookUp(fields.token)
                }}
              />
              <p className="field-hint">
                <Icon name="lock" size={14} /> It goes into your system keyring. Aira never shows it again, only its last four characters.
              </p>
              {errors.token && <p className="field-error">{errors.token}</p>}
              <p className="wizard-found" aria-live="polite">
                {checking && <span className="muted"><span className="braille" aria-hidden="true" /> Asking Telegram</span>}
                {!checking && preview && (
                  <span className="ok-line">
                    <Icon name="check" size={14} /> <span className="mono">@{preview.username}</span> · {preview.name}
                  </span>
                )}
              </p>
            </div>
            <details className="wizard-advanced">
              <summary>Who is allowed to talk to it</summary>
              <div className="field">
                <label htmlFor="wizard-owners" className="sr-only">Owner Telegram ids</label>
                <textarea
                  id="wizard-owners"
                  className="textarea mono"
                  rows={2}
                  spellCheck={false}
                  value={fields.ownerIds}
                  placeholder="123456789"
                  onChange={(e) => set('ownerIds', e.target.value)}
                />
                <p className="field-hint">
                  One Telegram id per line. Leave it empty and message the bot: it answers with your id and ignores everyone else until you add it.
                </p>
                {errors.ownerIds && <p className="field-error">{errors.ownerIds}</p>}
              </div>
            </details>
          </section>
        )}

        <div className="wizard-foot">
          {step > 0 ? (
            <button type="button" className="btn" onClick={back} disabled={creating}>
              <Icon name="chevronLeft" size={15} /> Back
            </button>
          ) : (
            onCancel && (
              <button type="button" className="btn" onClick={onCancel} disabled={creating}>
                Cancel
              </button>
            )
          )}
          <span className="wizard-count muted">{step + 1} of {STEPS.length}</span>
          {last ? (
            <button type="button" className="btn btn-primary" onClick={() => void finish()} disabled={creating || checking}>
              {creating ? 'Creating' : 'Create bot'}
            </button>
          ) : (
            <button type="button" className="btn btn-primary" onClick={next}>
              Next <Icon name="chevronRight" size={15} />
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
