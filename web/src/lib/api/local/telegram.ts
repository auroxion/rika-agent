import { ApiError } from '../client'

export const TOKEN_PATTERN = /^\d{5,15}:[A-Za-z0-9_-]{30,50}$/
export const USERNAME_PATTERN = /^[A-Za-z][A-Za-z0-9_]{4,31}$/

export function maskToken(token: string): string {
  const [id = '', secret = ''] = token.split(':')
  return `${id.slice(0, 3)}…:${secret.slice(0, 2)}…${secret.slice(-4)}`
}

export interface BotFieldInput {
  name: string
  username: string
  token?: string
  webhookUrl: string
  prompt: string
}

export function validateBotFields(input: BotFieldInput, requireToken: boolean): Record<string, string> {
  const errors: Record<string, string> = {}
  if (input.name.trim().length < 2 || input.name.trim().length > 64) errors.name = 'Use 2 to 64 characters.'
  const username = input.username.replace(/^@/, '')
  if (!USERNAME_PATTERN.test(username) || !/bot$/i.test(username)) {
    errors.username = 'Telegram usernames are 5 to 32 letters, digits or underscores, and end in "bot".'
  }
  if (requireToken || input.token) {
    if (!input.token || !TOKEN_PATTERN.test(input.token.trim())) {
      errors.token = 'Paste the token from BotFather. It looks like 123456789:AAxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx.'
    }
  }
  if (input.webhookUrl.trim()) {
    if (!isPublicHttps(input.webhookUrl.trim())) errors.webhookUrl = 'Telegram only delivers to public HTTPS URLs.'
  }
  if (input.prompt.length > 4000) errors.prompt = 'Keep the prompt under 4,000 characters.'
  return errors
}

export function isPublicHttps(raw: string): boolean {
  try {
    const url = new URL(raw)
    if (url.protocol !== 'https:') return false
    const host = url.hostname
    if (host === 'localhost' || !host.includes('.')) return false
    if (/^(10\.|127\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.)/.test(host)) return false
    return true
  } catch {
    return false
  }
}

export function assertValidBot(input: BotFieldInput, requireToken: boolean): void {
  const errors = validateBotFields(input, requireToken)
  if (Object.keys(errors).length > 0) throw new ApiError('validation', 'Some fields need attention.', errors)
}

export function markdownToPlain(markdown: string): string {
  return markdown
    .replace(/```[\w-]*\n([\s\S]*?)```/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[(\d+)\]\(([^)]+)\)/g, '[$1]')
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, '$1 ($2)')
    .replace(/^\|\s*-+.*$/gm, '')
    .replace(/^\|\s*/gm, '')
    .replace(/\s*\|\s*/g, ' - ')
    .replace(/^>\s?/gm, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

export function clampTelegramText(text: string): string {
  return text.length <= 4096 ? text : `${text.slice(0, 4095)}…`
}
