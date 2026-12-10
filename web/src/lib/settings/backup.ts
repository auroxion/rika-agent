import { api, ApiError } from '../api'
import type { ImportSummary } from '../api/client'
import { normalizeSettings, withoutKeys, type AppSettings } from './schema'

export const BACKUP_FORMAT = 'relay-backup'
export const BACKUP_VERSION = 1
const MAX_BACKUP_CHARS = 64 * 1024 * 1024

export interface BackupBundle {
  format: typeof BACKUP_FORMAT
  version: number
  exportedAt: string
  /** Settings without any key or token. Secrets are never exported. */
  settings: AppSettings
  data: unknown
}

export async function createBackup(settings: AppSettings): Promise<string> {
  const data: unknown = JSON.parse(await api.data.exportAll())
  const bundle: BackupBundle = {
    format: BACKUP_FORMAT,
    version: BACKUP_VERSION,
    exportedAt: new Date().toISOString(),
    settings: withoutKeys(settings),
    data,
  }
  return JSON.stringify(bundle, null, 2)
}

export interface RestoreResult {
  settings: AppSettings
  summary: ImportSummary
}

export function parseBackup(text: string): BackupBundle {
  if (text.length > MAX_BACKUP_CHARS) throw new ApiError('validation', 'This file is larger than 64 MB.')
  let value: unknown
  try {
    value = JSON.parse(text)
  } catch {
    throw new ApiError('validation', 'This file is not valid JSON.')
  }
  const bundle = value as Partial<BackupBundle> | null
  if (!bundle || typeof bundle !== 'object') throw new ApiError('validation', 'This is not an Aira backup.')
  if (bundle.format !== BACKUP_FORMAT) throw new ApiError('validation', 'This is not an Aira backup file.')
  if (typeof bundle.version !== 'number' || bundle.version > BACKUP_VERSION) {
    throw new ApiError('validation', 'This backup was made by a newer version of Aira.')
  }
  if (typeof bundle.data !== 'object' || bundle.data === null) throw new ApiError('validation', 'The backup has no data in it.')
  return bundle as BackupBundle
}

export async function restoreBackup(text: string, current: AppSettings): Promise<RestoreResult> {
  const bundle = parseBackup(text)
  const summary = await api.data.importAll(JSON.stringify(bundle.data))
  const restored = normalizeSettings(bundle.settings)
  // Keys are not part of a backup, so keep the ones already saved in this browser.
  return { settings: { ...restored, providers: current.providers, customProviders: current.customProviders }, summary }
}
