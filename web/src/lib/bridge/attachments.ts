import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * Files staged on the chat in the bridge. A staged item is injected into the
 * next run, which is how a cloned repository or a host path reaches the agent
 * without the browser ever holding the bytes.
 */
export interface StagedAttachment {
  id: string
  label: string
  media_type: string
  size_bytes: number
  directory_entries: string[]
}

/** The same rule the bridge applies, so a bad URL is refused before a request. */
export function repositoryUrlProblem(url: string): string | null {
  const value = url.trim()
  if (!value) return 'Enter a repository URL.'
  if (value.length > 2048) return 'That URL is too long.'
  if (/^git@[A-Za-z0-9.-]+:[A-Za-z0-9._/-]+(?:\.git)?$/.test(value)) return null
  try {
    const parsed = new URL(value)
    if (!['https:', 'ssh:'].includes(parsed.protocol)) return 'Use an HTTPS or SSH repository URL.'
    if (parsed.username || parsed.password) return 'Remove the credentials from the URL.'
    if (!parsed.hostname) return 'That URL has no host.'
    return null
  } catch {
    return 'That is not a URL. Try https://host/owner/repo.git'
  }
}

export async function listStaged(chatId: string): Promise<StagedAttachment[]> {
  const config = bridgeConfig()
  if (!config) return []
  const body = await bridgeFetch<{ attachments: StagedAttachment[] }>(config, `/api/attachments/${encodeURIComponent(chatId)}`)
  return body.attachments ?? []
}

export async function cloneRepository(chatId: string, repositoryUrl: string): Promise<StagedAttachment> {
  const config = bridgeConfig()
  if (!config) throw new Error('Connect this page to a running Aira bridge to clone a repository.')
  const body = await bridgeFetch<{ attachment: StagedAttachment }>(config, '/api/attachments/git', {
    method: 'POST',
    body: JSON.stringify({ chat_id: chatId, repository_url: repositoryUrl.trim() }),
  })
  return body.attachment
}

export async function removeStaged(chatId: string, attachmentId: string): Promise<void> {
  const config = bridgeConfig()
  if (!config) return
  await bridgeFetch<unknown>(config, `/api/attachments/${encodeURIComponent(chatId)}/${encodeURIComponent(attachmentId)}`, {
    method: 'DELETE',
  })
}
