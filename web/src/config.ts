export const APP_NAME = 'Aira'
export const APP_DESCRIPTOR = 'Agent'

export const LIMITS = {
  attachmentBytes: 200 * 1024,
  attachmentsPerMessage: 4,
  promptChars: 20_000,
  subAgentsMax: 5,
  workerPool: 3,
  botPromptChars: 4_000,
} as const

export const TEXT_MIME_PREFIXES = ['text/'] as const
export const TEXT_EXTENSIONS = [
  'md', 'txt', 'csv', 'json', 'yaml', 'yml', 'toml', 'ini', 'log', 'xml', 'html', 'css',
  'js', 'jsx', 'ts', 'tsx', 'py', 'rs', 'go', 'c', 'h', 'cpp', 'hpp', 'java', 'sh', 'sql',
] as const
