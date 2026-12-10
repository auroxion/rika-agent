import type { BridgeSocket } from './socket'

type Kind = 'run' | 'channel'

interface Entry {
  socket: BridgeSocket
  kind: Kind
}

/**
 * Sockets open for a chat, by chat. A block is answered on the socket that
 * received it, or on any socket for that chat: the bridge keeps pending blocks
 * per chat, so an idle channel can still answer a run that outlived a reload.
 */
const live = new Map<string, Entry[]>()

export function registerSocket(chatId: string, socket: BridgeSocket, kind: Kind): () => void {
  const entries = live.get(chatId) ?? []
  live.set(chatId, [...entries, { socket, kind }])
  return () => {
    const next = (live.get(chatId) ?? []).filter((entry) => entry.socket !== socket)
    if (next.length === 0) live.delete(chatId)
    else live.set(chatId, next)
  }
}

export function answerBlock(chatId: string, blockId: string, answer: unknown): boolean {
  const entries = live.get(chatId)
  if (!entries || entries.length === 0) return false
  const target = entries.find((entry) => entry.kind === 'run') ?? entries[0]
  target.socket.send({ type: 'block_answer', chat_id: chatId, block_id: blockId, answer })
  return true
}

export function hasSocket(chatId: string): boolean {
  return (live.get(chatId)?.length ?? 0) > 0
}

/**
 * Send a frame that is not an answer to a block: the chat's idle channel when one
 * is open, otherwise whichever socket the chat has. The terminal goes to the
 * channel so its output outlives the run that asked for it.
 */
export function sendFrame(chatId: string, frame: Record<string, unknown>): boolean {
  const entries = live.get(chatId)
  if (!entries || entries.length === 0) return false
  const target = entries.find((entry) => entry.kind === 'channel') ?? entries[0]
  target.socket.send(frame)
  return true
}
