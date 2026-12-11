import { ApiError } from '../api/client'
import type { BridgeConfig } from './config'

export interface BridgeFrame {
  type: string
  [key: string]: unknown
}

type FrameHandler = (frame: BridgeFrame) => void
type CloseHandler = (code: number) => void

/** Close codes the bridge uses for a connection it will never accept. */
const TERMINAL_CLOSE = new Set([4400, 4401, 4403])

/**
 * The chat socket. The bridge expects `{type: "authenticate", token}` as the very
 * first frame and then speaks a stream of JSON frames, so the token is sent here
 * rather than in a header.
 */
export class BridgeSocket {
  private socket: WebSocket | null = null
  private handlers = new Set<FrameHandler>()
  private closers = new Set<CloseHandler>()
  private outbox: string[] = []

  constructor(private readonly config: BridgeConfig) {}

  connect(): Promise<void> {
    if (this.socket && this.socket.readyState === WebSocket.OPEN) return Promise.resolve()
    const endpoint = new URL('/ws', this.config.baseUrl)
    endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:'
    const socket = new WebSocket(endpoint)
    this.socket = socket
    return new Promise<void>((resolve, reject) => {
      socket.onopen = () => {
        socket.send(JSON.stringify({ type: 'authenticate', token: this.config.token }))
        for (const frame of this.outbox.splice(0)) socket.send(frame)
        resolve()
      }
      socket.onmessage = (event) => {
        let frame: BridgeFrame
        try {
          frame = JSON.parse(String(event.data)) as BridgeFrame
        } catch {
          return
        }
        for (const handler of this.handlers) handler(frame)
      }
      socket.onerror = () => {
        reject(new ApiError('network', 'The Aira bridge socket failed to open.'))
      }
      socket.onclose = (event) => {
        if (this.socket === socket) this.socket = null
        for (const handler of this.closers) handler(event.code)
        if (!TERMINAL_CLOSE.has(event.code)) return
        const message =
          event.code === 4401
            ? 'The bridge rejected this connection. Check the bridge token.'
            : event.code === 4403
              ? 'Aira is locked. Open it before sending a message.'
              : 'The bridge closed this connection.'
        for (const handler of this.handlers) handler({ type: 'error', message })
      }
    })
  }

  send(frame: Record<string, unknown>): void {
    const text = JSON.stringify(frame)
    if (this.socket && this.socket.readyState === WebSocket.OPEN) this.socket.send(text)
    else this.outbox.push(text)
  }

  isOpen(): boolean {
    return this.socket?.readyState === WebSocket.OPEN
  }

  onClose(handler: CloseHandler): () => void {
    this.closers.add(handler)
    return () => {
      this.closers.delete(handler)
    }
  }

  onFrame(handler: FrameHandler): () => void {
    this.handlers.add(handler)
    return () => {
      this.handlers.delete(handler)
    }
  }

  close(): void {
    const socket = this.socket
    this.socket = null
    this.handlers.clear()
    this.closers.clear()
    this.outbox = []
    socket?.close(1000, 'client closed')
  }
}
