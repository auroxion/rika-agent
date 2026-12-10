import { create } from 'zustand'
import { ApiError } from '../api'
import { sendFrame } from './blocks'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * The chat's guest terminal.
 *
 * The bridge owns the terminal: it starts one isolated MachineBox guest per chat
 * after an explicit approval, opens that guest's terminal service and forwards
 * the bytes. Nothing here can fall back to a host shell, and no frame is invented
 * on this side, so the panel shows what the bridge reports and nothing else.
 */

export type TerminalStatus =
  | 'idle'
  | 'requesting'
  | 'requested'
  | 'starting'
  | 'ready'
  | 'failed'
  | 'closed'
  | 'unavailable'

interface TerminalState {
  chatId: string | null
  open: boolean
  status: TerminalStatus
  requestId: string
  approvalNonce: string
  sessionId: string
  image: string
  message: string
}

interface MachineStatus {
  base_image_configured: boolean
  sandbox_image: string
  machine_running: boolean
  restore_note?: string | null
}

/** Output is kept outside React: a busy terminal emits frames far faster than a render. */
const MAX_BUFFER = 400_000
const KEEP_BUFFER = 200_000

interface Sink {
  text: string
  base: number
  listeners: Set<(chunk: string, base: number) => void>
}

const sinks = new Map<string, Sink>()

function sinkFor(chatId: string): Sink {
  let sink = sinks.get(chatId)
  if (!sink) {
    sink = { text: '', base: 0, listeners: new Set() }
    sinks.set(chatId, sink)
  }
  return sink
}

function appendOutput(chatId: string, chunk: string): void {
  const sink = sinkFor(chatId)
  sink.text += chunk
  if (sink.text.length > MAX_BUFFER) {
    const cut = sink.text.length - KEEP_BUFFER
    sink.text = sink.text.slice(cut)
    sink.base += cut
  }
  for (const listener of sink.listeners) listener(chunk, sink.base)
}

/** Subscribe to terminal output. The callback gets the new chunk, and the offset
 *  the buffer now starts at, so a consumer can tell when old output was dropped. */
export function subscribeOutput(chatId: string, listener: (chunk: string, base: number) => void): () => void {
  const sink = sinkFor(chatId)
  sink.listeners.add(listener)
  return () => {
    sink.listeners.delete(listener)
  }
}

/** Everything the guest has sent so far, for a panel that mounted after output began. */
export function readOutput(chatId: string): string {
  return sinks.get(chatId)?.text ?? ''
}

export function clearOutput(chatId: string): void {
  const sink = sinkFor(chatId)
  sink.text = ''
  sink.base = 0
}

const initial = {
  chatId: null as string | null,
  open: false,
  status: 'idle' as TerminalStatus,
  requestId: '',
  approvalNonce: '',
  sessionId: '',
  image: '',
  message: '',
}

function reasonOf(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback
}

export const useTerminal = create<TerminalState & {
  openFor: (chatId: string) => Promise<void>
  hide: () => void
  request: (chatId: string) => Promise<void>
  approve: () => void
  sendInput: (data: string) => void
  resize: (columns: number, rows: number) => void
  ingest: (chatId: string, frame: Record<string, unknown>) => void
}>(() => ({
  ...initial,

  /** Open the panel for a chat and ask the bridge where that chat's VM stands. */
  openFor: async (chatId) => {
    const state = useTerminal.getState()
    if (state.chatId !== chatId) {
      clearOutput(chatId)
      useTerminal.setState({ ...initial, chatId, open: true })
    } else {
      useTerminal.setState({ open: true })
    }
    if (useTerminal.getState().status === 'ready') return
    await useTerminal.getState().request(chatId)
  },

  hide: () => useTerminal.setState({ open: false }),

  request: async (chatId) => {
    const config = bridgeConfig()
    if (!config) {
      useTerminal.setState({ status: 'unavailable', message: 'Connect the local bridge to open a terminal.' })
      return
    }
    useTerminal.setState({ status: 'requesting', message: '' })
    try {
      const status = await bridgeFetch<MachineStatus>(config, `/api/machine/status/${encodeURIComponent(chatId)}`)
      if (!status.base_image_configured) {
        useTerminal.setState({
          status: 'unavailable',
          image: '',
          message: 'Set a sandbox image in Settings before starting a chat computer.',
        })
        return
      }
      if (!sendFrame(chatId, { type: 'machine_request', chat_id: chatId })) {
        useTerminal.setState({ status: 'unavailable', message: 'The bridge is not connected. Reconnect and try again.' })
        return
      }
      useTerminal.setState({ image: status.sandbox_image })
    } catch (error) {
      useTerminal.setState({ status: 'failed', message: reasonOf(error, 'The bridge did not report this chat machine.') })
    }
  },

  /** Approve the one pending start. The nonce is the bridge's, not this panel's. */
  approve: () => {
    const { chatId, requestId, approvalNonce } = useTerminal.getState()
    if (!chatId || !requestId || !approvalNonce) return
    useTerminal.setState({ status: 'starting', message: '' })
    sendFrame(chatId, { type: 'machine_approve', chat_id: chatId, request_id: requestId, approval_nonce: approvalNonce })
  },

  sendInput: (data) => {
    const { chatId, status } = useTerminal.getState()
    if (!chatId || status !== 'ready') return
    sendFrame(chatId, { type: 'terminal_bytes', chat_id: chatId, data })
  },

  resize: (columns, rows) => {
    const { chatId, status } = useTerminal.getState()
    if (!chatId || status !== 'ready') return
    const clamp = (value: number) => String(Math.max(1, Math.min(512, Math.round(value))))
    sendFrame(chatId, { type: 'terminal_resize', chat_id: chatId, columns: clamp(columns), rows: clamp(rows) })
  },

  ingest: (chatId, frame) => {
    const state = useTerminal.getState()
    if (state.chatId !== chatId) return
    switch (frame.type) {
      case 'machine_start_requested':
        useTerminal.setState({
          status: 'requested',
          requestId: String(frame.request_id ?? ''),
          approvalNonce: String(frame.approval_nonce ?? ''),
          message: '',
        })
        return
      case 'machine_start_unavailable':
        useTerminal.setState({ status: 'unavailable', message: String(frame.message ?? 'This chat cannot start a computer yet.') })
        return
      case 'terminal_ready':
        useTerminal.setState({ status: 'ready', sessionId: String(frame.session_id ?? ''), message: '', open: true })
        return
      case 'terminal_failed': {
        const error = frame.error as { message?: string } | undefined
        useTerminal.setState({
          status: 'failed',
          sessionId: '',
          message: error?.message ?? 'The guest terminal is unavailable.',
        })
        return
      }
      case 'terminal_closed':
        useTerminal.setState({ status: 'closed', sessionId: '', message: 'The guest terminal closed.' })
        return
      case 'terminal_not_ready':
        useTerminal.setState({ message: String(frame.message ?? 'Confirm and start the chat computer first.') })
        return
      case 'terminal_bytes':
        if (typeof frame.data === 'string') appendOutput(chatId, frame.data)
        return
      default:
        return
    }
  },
}))

/** Frames that belong to the terminal, so the chat channel can route them here. */
export function isTerminalFrame(type: string): boolean {
  return (
    type === 'machine_start_requested' ||
    type === 'machine_start_unavailable' ||
    type === 'terminal_ready' ||
    type === 'terminal_failed' ||
    type === 'terminal_closed' ||
    type === 'terminal_not_ready' ||
    type === 'terminal_bytes'
  )
}
