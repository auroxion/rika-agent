const PREFIX = 'relay-ghost:'
/** Without the Web Locks API, a ghost chat idle for this long is treated as abandoned. */
const FALLBACK_IDLE_MS = 15 * 60 * 1000

/** Marks a ghost chat as open in this tab. The lock is released when the tab closes or when the returned function runs. */
export function holdGhost(id: string): () => void {
  if (typeof navigator === 'undefined' || !navigator.locks) return () => undefined
  let release: () => void = () => undefined
  const held = new Promise<void>((resolve) => { release = resolve })
  void navigator.locks.request(`${PREFIX}${id}`, () => held).catch(() => undefined)
  return release
}

/** Ids of ghost chats open in any tab, or null when the browser cannot say. */
export async function openGhosts(): Promise<Set<string> | null> {
  if (typeof navigator === 'undefined' || !navigator.locks?.query) return null
  try {
    const { held = [] } = await navigator.locks.query()
    return new Set(held.map((l) => l.name ?? '').filter((n) => n.startsWith(PREFIX)).map((n) => n.slice(PREFIX.length)))
  } catch {
    return null
  }
}

export function abandoned(updatedAt: number, now: number): boolean {
  return now - updatedAt > FALLBACK_IDLE_MS
}
