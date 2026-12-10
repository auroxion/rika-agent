import { BridgeSocket } from './socket'

/**
 * Sockets currently carrying a run, per chat. A block is answered on the same
 * socket that received it, because that is the connection the bridge is waiting
 * on: a fresh socket has no pending block of its own.
 */
const live = new Map<string, BridgeSocket>()

export function registerRunSocket(chatId: string, socket: BridgeSocket): () => void {
  live.set(chatId, socket)
  return () => {
    if (live.get(chatId) === socket) live.delete(chatId)
  }
}

export function answerBlock(chatId: string, blockId: string, answer: unknown): boolean {
  const socket = live.get(chatId)
  if (!socket) return false
  socket.send({ type: 'block_answer', chat_id: chatId, block_id: blockId, answer })
  return true
}

export function hasRunSocket(chatId: string): boolean {
  return live.has(chatId)
}
