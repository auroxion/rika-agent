import Dexie, { type Table } from 'dexie'
import type { BotLog, Chat, Message, Project, Skill, SubAgent, TelegramBot } from '../types'
import { uid } from './util'

class AiraWebDB extends Dexie {
  chats!: Table<Chat, string>
  messages!: Table<Message, string>
  agents!: Table<SubAgent, string>
  projects!: Table<Project, string>
  skills!: Table<Skill, string>
  bots!: Table<TelegramBot, string>
  botLogs!: Table<BotLog, string>
  secrets!: Table<{ id: string; value: string; updatedAt: number }, string>

  constructor() {
    super('relay')
    this.version(1).stores({
      chats: 'id, projectId, updatedAt',
      messages: 'id, chatId, createdAt, [chatId+createdAt]',
      agents: 'id, messageId, parentChatId',
      projects: 'id, updatedAt',
      skills: 'id, source, trigger',
      bots: 'id, createdAt',
      botLogs: 'id, botId, at, [botId+at]',
    })
    this.version(2).stores({ secrets: 'id' })
    this.on('populate', (tx) => {
      void tx.table<Skill, string>('skills').bulkAdd(builtInSkills())
    })
  }
}

export function builtInSkills(): Skill[] {
  return [
    {
      id: uid('skill'),
      name: 'Summarize',
      trigger: 'summarize',
      description: 'Condense any input into the points that matter.',
      prompt: 'Condense the input into at most five points, each under 20 words. Keep numbers and names exact.',
      source: 'built-in',
      enabled: true,
      format: 'bullets',
    },
    {
      id: uid('skill'),
      name: 'Review code',
      trigger: 'review',
      description: 'Static checks on attached source files: secrets, unsafe calls, long lines.',
      prompt: 'Review the attached code. Report concrete findings with line numbers, ordered by severity.',
      source: 'built-in',
      enabled: true,
      format: 'review',
    },
    {
      id: uid('skill'),
      name: 'Compare options',
      trigger: 'compare',
      description: 'Lay two options side by side in a table.',
      prompt: 'Compare the two options named in the request across the same criteria, one row per criterion.',
      source: 'built-in',
      enabled: true,
      format: 'table',
    },
    {
      id: uid('skill'),
      name: 'Step by step',
      trigger: 'steps',
      description: 'Turn the answer into an ordered procedure.',
      prompt: 'Rewrite the answer as numbered steps. Each step starts with a verb and fits on one line.',
      source: 'built-in',
      enabled: true,
      format: 'steps',
    },
  ]
}

export const db = new AiraWebDB()
