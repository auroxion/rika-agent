import type { Block } from '../api/types'
import { useBlocks } from '../store/blocks'
import { registerSocket } from './blocks'
import { bridgeConfig } from './config'
import { BridgeSocket } from './socket'
import { isTerminalFrame, useTerminal } from './terminal'
import { useToolPolicy } from './toolPolicy'

/** Close codes the bridge uses for a connection it will never accept. */
const TERMINAL_CLOSE = new Set([4400, 4401, 4403])

/**
 * An idle socket for one chat, open while the thread is on screen.
 *
 * A run's socket dies with the run, so a pending block from a run that outlived a
 * page reload was invisible and unanswerable. This channel asks the bridge to
 * replay its pending blocks and stays open so the answer has somewhere to go.
 */
export function openChatChannel(chatId: string): () => void {
  const config = bridgeConfig()
  if (!config) return () => {}

  let disposed = false
  let socket: BridgeSocket | null = null
  let detachFrames: () => void = () => {}
  let detachClose: () => void = () => {}
  let release: () => void = () => {}
  let retry: ReturnType<typeof setTimeout> | undefined
  let backoff = 1200

  const connect = () => {
    if (disposed) return
    const next = new BridgeSocket(config)
    socket = next
    release = registerSocket(chatId, next, 'channel')
    detachFrames = next.onFrame((frame) => {
      if (frame.type === 'block' && frame.block) {
        useBlocks.getState().add(chatId, frame.block as Block)
      }
      if (isTerminalFrame(frame.type)) useTerminal.getState().ingest(chatId, frame)
      if (frame.type === 'tool_policy_updated') useToolPolicy.getState().applyFrame(chatId, frame)
    })
    detachClose = next.onClose((code) => {
      release()
      if (disposed || TERMINAL_CLOSE.has(code)) return
      retry = setTimeout(connect, backoff)
      backoff = Math.min(backoff * 2, 15_000)
    })
    void next
      .connect()
      .then(() => {
        if (disposed || !next.isOpen()) return
        backoff = 1200
        // The bridge is the only source of truth for what is still pending.
        useBlocks.getState().clear(chatId)
        next.send({ type: 'pending_blocks', chat_id: chatId })
      })
      .catch(() => {
        /* the gate already reports an unreachable bridge */
      })
  }

  connect()

  return () => {
    disposed = true
    if (retry) clearTimeout(retry)
    detachFrames()
    detachClose()
    release()
    socket?.close()
  }
}
