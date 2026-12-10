import { ApiError } from '../api'
import { downloadText } from '../clipboard'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * Moving a chat in and out of Aira.
 *
 * The bridge can duplicate a chat, export one as JSON (the import format),
 * Markdown or HTML with tool evidence and archived branches left out, and import
 * a document it exported. The web did none of the three, so a chat could only be
 * copied by hand and an export had no way back in.
 */

export type ExportFormat = 'json' | 'markdown' | 'html'

interface JsonExport {
  format: string
  conversation: { title?: string }
  messages: unknown[]
}

interface DocumentExport {
  format: string
  conversation: { title?: string }
  message_count: number
  document: string
}

export interface ImportedChat {
  conversation: { id: string; title: string }
}

const EXTENSIONS: Record<ExportFormat, string> = { json: 'json', markdown: 'md', html: 'html' }
const MEDIA: Record<ExportFormat, string> = { json: 'application/json', markdown: 'text/markdown', html: 'text/html' }

function slug(title: string): string {
  return title.replace(/[^\w-]+/g, '-').replace(/^-+|-+$/g, '').toLowerCase() || 'chat'
}

/** Download the bridge's own export, which is the document it can import again. */
export async function exportChat(chatId: string, title: string, format: ExportFormat): Promise<void> {
  const config = bridgeConfig()
  if (!config) throw new ApiError('validation', 'Connect the local bridge to export this chat.')
  const body = await bridgeFetch<JsonExport & DocumentExport>(config, `/api/conversations/${encodeURIComponent(chatId)}/export?format=${format}`)
  const text = format === 'json' ? JSON.stringify(body, null, 2) : body.document
  downloadText(`${slug(title || body.conversation?.title || 'chat')}.${EXTENSIONS[format]}`, text, MEDIA[format])
}

export async function duplicateChat(chatId: string): Promise<ImportedChat['conversation']> {
  const config = bridgeConfig()
  if (!config) throw new ApiError('validation', 'Connect the local bridge to duplicate this chat.')
  const body = await bridgeFetch<ImportedChat>(config, `/api/conversations/${encodeURIComponent(chatId)}/duplicate`, { method: 'POST' })
  return body.conversation
}

/** Import a conversation document this bridge exported. The format is checked here first. */
export async function importChat(file: File): Promise<ImportedChat['conversation']> {
  const config = bridgeConfig()
  if (!config) throw new ApiError('validation', 'Connect the local bridge to import a chat.')
  let parsed: unknown
  try {
    parsed = JSON.parse(await file.text())
  } catch {
    throw new ApiError('validation', `${file.name} is not a JSON chat export.`)
  }
  if (!parsed || typeof parsed !== 'object' || (parsed as { format?: string }).format !== 'aira-desktop-conversation-v1') {
    throw new ApiError('validation', `${file.name} is not an Aira chat export.`)
  }
  const body = await bridgeFetch<ImportedChat>(config, '/api/conversations/import', {
    method: 'POST',
    body: JSON.stringify(parsed),
  })
  return body.conversation
}
