import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ClipboardEvent, type DragEvent, type KeyboardEvent } from 'react'
import { LIMITS, TEXT_EXTENSIONS } from '../../config'
import type { Attachment, Mode, Skill } from '../../lib/api/types'
import { formatBytes } from '../../lib/format'
import { useCoarsePointer } from '../../lib/hooks/useMedia'
import { useSkillsSwitch } from '../../lib/bridge/skillsSwitch'
import { useSkills } from '../../lib/store/skills'
import { useChatSkills } from '../../lib/bridge/chatSkills'
import { bridgeConfig } from '../../lib/bridge/config'
import { useCommands } from '../../lib/bridge/commands'
import { useDrops } from '../../lib/store/drops'
import { useThread } from '../../lib/store/thread'
import type { SendInput } from '../../lib/store/thread'
import { useUi } from '../../lib/store/ui'
import { Icon } from '../common/Icon'
import { ChatModelSwitcher } from './ChatModelSwitcher'
import { CloneRepository } from './CloneRepository'

interface Props {
  initialMode: Mode
  busy: boolean
  disabled?: boolean
  /** The chat can be read and nothing can be sent from it (a deleted bot's chat).
   *  The footer is then inert and dimmed, not merely a disabled send button. */
  inertFooter?: boolean
  placeholder?: string
  onSend: (input: SendInput) => void
  onStop?: () => void
  onModeChange?: (mode: Mode) => void
  autoFocus?: boolean
  /** Set once the chat exists: shows the pinned model next to the send button. */
  modelChatId?: string
}

const AGENTIC = /\b(compare|research|analy[sz]e|review|audit|step by step|and then|investigate|summari[sz]e|plan)\b/i
const MENTION_AT_CARET = /(^|\s)@([a-z0-9-]*)$/
// A slash command is the whole message, so completion reads the text, not the caret.
const SLASH_NAME = /^\/([a-z]*)$/
const SLASH_SKILL = /^\/skills\s+([a-z0-9-]*)$/

function isTextFile(file: File): boolean {
  if (file.type.startsWith('text/')) return true
  const ext = file.name.split('.').pop()?.toLowerCase() ?? ''
  return (TEXT_EXTENSIONS as readonly string[]).includes(ext)
}

async function readAttachment(file: File): Promise<Attachment> {
  const text = await file.text()
  if (text.includes('\u0000')) throw new Error(`${file.name} looks like a binary file.`)
  return { id: crypto.randomUUID?.() ?? `${file.name}-${file.size}-${file.lastModified}`, name: file.name, size: file.size, mime: file.type || 'text/plain', text }
}

export function Composer({ initialMode, busy, disabled, inertFooter, placeholder, onSend, onStop, onModeChange, autoFocus, modelChatId }: Props) {
  const [text, setText] = useState('')
  const [mode, setMode] = useState<Mode>(initialMode)
  const [files, setFiles] = useState<Attachment[]>([])
  const pendingDrops = useDrops((s) => s.pending)
  const takeDrops = useDrops((s) => s.take)
  const [dragging, setDragging] = useState(false)
  const [caret, setCaret] = useState(0)
  const [active, setActive] = useState(0)
  const [mentionDismissed, setMentionDismissed] = useState(false)
  const [slashDismissed, setSlashDismissed] = useState(false)
  const [slashActive, setSlashActive] = useState(0)
  const [cloning, setCloning] = useState(false)
  const hasBridge = useMemo(() => Boolean(bridgeConfig()), [])
  const area = useRef<HTMLTextAreaElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const coarse = useCoarsePointer()
  const skills = useSkills((s) => s.skills)
  const loadSkills = useSkills((s) => s.load)
  const toast = useUi((s) => s.toast)
  const seed = useUi((s) => s.composerSeed)
  const lastSeed = useRef(0)

  const commands = useCommands((s) => s.commands)
  const loadCommands = useCommands((s) => s.load)

  useEffect(() => void loadSkills(), [loadSkills])
  useEffect(() => void loadCommands(), [loadCommands])
  useEffect(() => setMode(initialMode), [initialMode])

  useEffect(() => {
    if (!seed || seed.nonce === lastSeed.current) return
    lastSeed.current = seed.nonce
    setText(seed.text)
    if (seed.mode) {
      setMode(seed.mode)
      onModeChange?.(seed.mode)
    }
    requestAnimationFrame(() => area.current?.focus())
  }, [seed, onModeChange])

  useEffect(() => {
    if (autoFocus) area.current?.focus()
  }, [autoFocus])

  useLayoutEffect(() => {
    const el = area.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 240)}px`
  }, [text])

  const { enabled: skillsOn } = useSkillsSwitch()
  // With a bridge, a chat's own active skills are the truth; the library is what
  // the Skills page edits, not what this conversation can reach.
  const chatSkills = useChatSkills((s) => s.skills)
  const chatId = useThread((s) => s.chatId)
  const chatSkillOwner = useChatSkills((s) => s.chatId)
  const enabled = useMemo(() => {
    // The switch comes first: with skills off, a chat's own active list must not put
    // a name back in the @ menu that the runtime would no longer honour.
    if (!skillsOn) return []
    if (chatSkillOwner && chatSkillOwner === chatId && chatSkills.length > 0) {
      return chatSkills
        .filter((skill) => skill.active)
        .map((skill) => ({
          id: skill.id, name: skill.name, description: skill.description, prompt: '',
          trigger: skill.id, source: 'custom' as const, enabled: true, format: 'default' as const,
        }))
    }
    return skills.filter((s) => s.enabled)
  }, [chatId, chatSkillOwner, chatSkills, skills, skillsOn])
  interface Completion {
    key: string
    label: string
    detail: string
    insert: string
  }

  const slash = useMemo((): { kind: 'command' | 'skill'; items: Completion[] } | null => {
    if (slashDismissed) return null
    const named = SLASH_NAME.exec(text)
    if (named) {
      const prefix = named[1].toLowerCase()
      const items = commands
        .filter((command) => command.name.startsWith(prefix))
        .map((command) => ({
          key: command.name,
          label: `/${command.name}`,
          detail: `${command.arguments ? `${command.arguments} ` : ''}${command.description}`.trim(),
          insert: command.arguments ? `/${command.name} ` : `/${command.name}`,
        }))
      return items.length ? { kind: 'command', items } : null
    }
    const skillArg = SLASH_SKILL.exec(text)
    if (skillArg) {
      const prefix = skillArg[1].toLowerCase()
      const items = enabled
        .filter((skill) => skill.trigger.startsWith(prefix) || skill.name.toLowerCase().startsWith(prefix))
        .slice(0, 8)
        .map((skill) => ({
          key: skill.id,
          label: `/skills ${skill.trigger}`,
          detail: skill.name,
          insert: `/skills ${skill.trigger} `,
        }))
      return items.length ? { kind: 'skill', items } : null
    }
    return null
  }, [commands, enabled, slashDismissed, text])

  useEffect(() => setSlashActive(0), [slash?.kind, slash?.items.length])
  useEffect(() => setSlashDismissed(false), [text])

  const insertSlash = (item: Completion) => {
    setText(item.insert)
    const position = item.insert.length
    requestAnimationFrame(() => {
      area.current?.focus()
      area.current?.setSelectionRange(position, position)
      setCaret(position)
    })
  }

  const mention = MENTION_AT_CARET.exec(text.slice(0, caret))
  const options = useMemo(() => {
    if (!mention || mentionDismissed) return []
    const prefix = (mention[2] ?? '').toLowerCase()
    return enabled.filter((s) => s.trigger.startsWith(prefix) || s.name.toLowerCase().startsWith(prefix)).slice(0, 6)
  }, [mention, enabled, mentionDismissed])

  useEffect(() => setActive(0), [options.length])
  useEffect(() => setMentionDismissed(false), [text])

  const insertMention = (skill: Skill) => {
    if (!mention) return
    const start = caret - (mention[2]?.length ?? 0) - 1
    const next = `${text.slice(0, start)}@${skill.trigger} ${text.slice(caret)}`
    const position = start + skill.trigger.length + 2
    setText(next)
    requestAnimationFrame(() => {
      area.current?.focus()
      area.current?.setSelectionRange(position, position)
      setCaret(position)
    })
  }

  const addFiles = useCallback(async (list: FileList | File[]) => {
    const incoming = [...list]
    if (files.length + incoming.length > LIMITS.attachmentsPerMessage) {
      toast(`Attach up to ${LIMITS.attachmentsPerMessage} files per message.`, 'error')
      return
    }
    const accepted: Attachment[] = []
    for (const file of incoming) {
      if (!isTextFile(file)) { toast(`${file.name} is not a text or code file.`, 'error'); continue }
      if (file.size > LIMITS.attachmentBytes) { toast(`${file.name} is over ${formatBytes(LIMITS.attachmentBytes)}.`, 'error'); continue }
      try {
        accepted.push(await readAttachment(file))
      } catch (error) {
        toast(error instanceof Error ? error.message : `Could not read ${file.name}.`, 'error')
      }
    }
    if (accepted.length) setFiles((prev) => [...prev, ...accepted])
  }, [files.length, toast])

  // Files dropped on the window arrive through the shell; they are already read.
  useEffect(() => {
    if (!pendingDrops.length) return
    const incoming = takeDrops()
    setFiles((prev) => [...prev, ...incoming].slice(0, LIMITS.attachmentsPerMessage))
  }, [pendingDrops.length, takeDrops])

  const submit = () => {
    if (busy || disabled) return
    const byTrigger = new Map(enabled.map((s) => [s.trigger, s]))
    const used: string[] = []
    const prompt = text
      .replace(/(^|\s)@([a-z][a-z0-9-]*)(?=\s|$)/g, (match, lead: string, trigger: string) => {
        const skill = byTrigger.get(trigger)
        if (!skill) return match
        if (!used.includes(skill.id)) used.push(skill.id)
        return lead
      })
      .replace(/[ \t]{2,}/g, ' ')
      .trim()
    if (!prompt && files.length === 0) return
    if (prompt.length > LIMITS.promptChars) {
      toast(`Messages are limited to ${LIMITS.promptChars.toLocaleString('en-US')} characters.`, 'error')
      return
    }
    onSend({ prompt, mode, attachments: files, skillIds: used })
    setText('')
    setFiles([])
  }

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (slash && slash.items.length > 0) {
      const count = slash.items.length
      if (event.key === 'ArrowDown') { event.preventDefault(); setSlashActive((i) => (i + 1) % count); return }
      if (event.key === 'ArrowUp') { event.preventDefault(); setSlashActive((i) => (i - 1 + count) % count); return }
      if (event.key === 'Enter' || event.key === 'Tab') {
        event.preventDefault()
        const pick = slash.items[slashActive]
        if (pick) insertSlash(pick)
        return
      }
      if (event.key === 'Escape') { event.preventDefault(); setSlashDismissed(true); return }
    }
    if (options.length > 0) {
      if (event.key === 'ArrowDown') { event.preventDefault(); setActive((i) => (i + 1) % options.length); return }
      if (event.key === 'ArrowUp') { event.preventDefault(); setActive((i) => (i - 1 + options.length) % options.length); return }
      if (event.key === 'Enter' || event.key === 'Tab') { event.preventDefault(); const pick = options[active]; if (pick) insertMention(pick); return }
      if (event.key === 'Escape') { event.preventDefault(); setMentionDismissed(true); return }
    }
    if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
      const modified = event.metaKey || event.ctrlKey
      if (modified || (!event.shiftKey && !coarse)) {
        event.preventDefault()
        submit()
      }
    }
  }

  const onPaste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
    const pasted = [...event.clipboardData.files]
    if (pasted.length) {
      event.preventDefault()
      void addFiles(pasted)
    }
  }

  const onDrop = (event: DragEvent) => {
    event.preventDefault()
    setDragging(false)
    if (event.dataTransfer.files.length) void addFiles(event.dataTransfer.files)
  }

  const switchMode = (next: Mode) => {
    setMode(next)
    onModeChange?.(next)
  }

  const canSend = !busy && !disabled && (text.trim().length > 0 || files.length > 0)
  const suggestAgent = mode === 'fast' && text.length > 140 && AGENTIC.test(text)

  return (
    <form
      className="composer"
      data-dragging={dragging}
      data-inert={inertFooter ? 'true' : undefined}
      onSubmit={(e) => { e.preventDefault(); submit() }}
      onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); setDragging(true) } }}
      onDragLeave={(e) => { if (e.currentTarget === e.target) setDragging(false) }}
      onDrop={onDrop}
    >
      {slash && slash.items.length > 0 && (
        <ul className="mention slash" role="listbox" aria-label={slash.kind === 'command' ? 'Slash commands' : 'Chat skills'}>
          {slash.items.map((item, i) => (
            <li key={item.key} role="presentation">
              <button
                type="button"
                role="option"
                aria-selected={i === slashActive}
                className="mention-item"
                onMouseDown={(e) => { e.preventDefault(); insertSlash(item) }}
              >
                <span className="mono slash-label">{item.label}</span>
                <span className="muted slash-detail">{item.detail}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {options.length > 0 && (
        <ul className="mention" role="listbox" aria-label="Skills">
          {options.map((s, i) => (
            <li key={s.id} role="presentation">
              <button
                type="button"
                role="option"
                aria-selected={i === active}
                className="mention-item"
                onMouseDown={(e) => { e.preventDefault(); insertMention(s) }}
              >
                <span className="mono">@{s.trigger}</span>
                <span className="muted">{s.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {files.length > 0 && (
        <ul className="composer-files" aria-label="Attached files">
          {files.map((f) => (
            <li key={f.id} className="chip">
              <Icon name="file" size={14} /> {f.name} <span className="muted">{formatBytes(f.size)}</span>
              <button type="button" className="chip-x" aria-label={`Remove ${f.name}`} onClick={() => setFiles((prev) => prev.filter((x) => x.id !== f.id))}>
                <Icon name="close" size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}

      <label htmlFor="composer-input" className="sr-only">Message</label>
      <textarea
        id="composer-input"
        ref={area}
        className="composer-input"
        rows={1}
        value={text}
        placeholder={
          placeholder ??
          (skillsOn
            ? mode === 'fast'
              ? 'Ask anything. Type / for commands, @ to use a skill.'
              : 'Describe the task. Type / for commands, @ to use a skill.'
            : mode === 'fast'
              ? 'Ask anything. Type / for commands.'
              : 'Describe the task. Type / for commands.')
        }
        disabled={disabled}
        onChange={(e) => { setText(e.target.value); setCaret(e.target.selectionStart) }}
        onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
        onKeyDown={onKeyDown}
        onPaste={onPaste}
        enterKeyHint="send"
      />

      <div className="composer-bar" inert={inertFooter || undefined}>
        <div className="composer-left">
          <input
            ref={picker}
            type="file"
            multiple
            hidden
            accept={TEXT_EXTENSIONS.map((e) => `.${e}`).join(',')}
            onChange={(e) => { if (e.target.files) void addFiles(e.target.files); e.target.value = '' }}
          />
          <button type="button" className="icon-btn" aria-label="Attach text or code files" title="Attach files" onClick={() => picker.current?.click()} disabled={disabled}>
            <Icon name="clip" />
          </button>
          {hasBridge && (
            <button type="button" className="icon-btn" aria-label="Clone a git repository" title="Clone a git repository into this chat" onClick={() => setCloning(true)} disabled={disabled}>
              <Icon name="code" />
            </button>
          )}
          {modelChatId && <ChatModelSwitcher chatId={modelChatId} />}
          <div className="segmented" role="group" aria-label="Mode">
            <button type="button" aria-pressed={mode === 'auto'} onClick={() => switchMode('auto')} title="Aira decides: a plain reply, or tools when the request needs them">Auto</button>
            <button type="button" aria-pressed={mode === 'fast'} onClick={() => switchMode('fast')} title="Always one streamed reply">Fast</button>
            <button type="button" aria-pressed={mode === 'agent'} onClick={() => switchMode('agent')} title="Always use tools, asking before a sandbox is needed">Agent</button>
          </div>
        </div>
        {busy ? (
          <button type="button" className="send-btn" onClick={onStop} aria-label="Stop generating">
            <Icon name="stop" size={18} />
          </button>
        ) : (
          <button type="submit" className="send-btn" disabled={!canSend} aria-label="Send message">
            <Icon name="send" size={18} />
          </button>
        )}
      </div>

      {suggestAgent && (
        <p className="composer-hint desc" role="status">
          This reads like a multi-step task.{' '}
          <button type="button" className="link-btn" onClick={() => switchMode('agent')}>Switch to Agent</button>
        </p>
      )}
      {dragging && <div className="drop-hint" aria-hidden="true">Drop text or code files to attach</div>}
      {cloning && <CloneRepository onClose={() => setCloning(false)} />}
    </form>
  )
}
