/** Telegram user ids are positive integers. */
export function parseOwnerIds(raw: string): { ids: number[]; invalid: string[] } {
  const ids: number[] = []
  const invalid: string[] = []
  for (const part of raw.split(/[\s,]+/)) {
    const value = part.trim()
    if (!value) continue
    if (!/^\d{4,20}$/.test(value)) {
      invalid.push(value)
      continue
    }
    const id = Number(value)
    if (!ids.includes(id)) ids.push(id)
  }
  return { ids, invalid }
}
