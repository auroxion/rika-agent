import { useEffect, useState } from 'react'
import { Icon } from '../common/Icon'

type LensFrame = {
  png_base64: string
  width: number
  height: number
  captured_at: number
  sequence: number
}

type BridgeWindow = Window & { __AIRA_BRIDGE__?: { token?: string; baseUrl?: string } }

function bridgeConfig() {
  const injected = (window as BridgeWindow).__AIRA_BRIDGE__
  const baseUrl = injected?.baseUrl || import.meta.env.VITE_AIRA_API_URL || 'http://127.0.0.1:8765'
  const token = injected?.token || import.meta.env.VITE_AIRA_BRIDGE_TOKEN || ''
  return { baseUrl: baseUrl.replace(/\/$/, ''), token }
}

/** Live guest display, subscribed only while an Agent-mode run is active.
 * The backend emits frames only after GUI tools are used; shell/file-only runs
 * therefore never cause framebuffer capture or image traffic.
 */
export function AgentLens({ chatId, enabled }: { chatId: string; enabled: boolean }) {
  const [frame, setFrame] = useState<LensFrame | null>(null)
  const [state, setState] = useState<'connecting' | 'idle' | 'streaming' | 'unavailable'>('idle')

  useEffect(() => {
    if (!enabled || !chatId) { setFrame(null); setState('idle'); return }
    const { baseUrl, token } = bridgeConfig()
    if (!token) { setState('idle'); return }
    const endpoint = new URL('/ws/machine-lens', baseUrl)
    endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:'
    let socket: WebSocket | null = null
    let retry: ReturnType<typeof setTimeout> | undefined
    let disposed = false
    setState('connecting')
    const connect = () => {
      if (disposed) return
      socket = new WebSocket(endpoint)
      socket.onopen = () => socket?.send(JSON.stringify({ type: 'authenticate', token, chat_id: chatId }))
      socket.onmessage = (message) => {
        try {
          const payload = JSON.parse(String(message.data)) as Record<string, unknown>
          if (payload.type === 'lens_ready') setState('idle')
          if (payload.type === 'lens_frame' && typeof payload.png_base64 === 'string') {
            setFrame({
              png_base64: payload.png_base64,
              width: Number(payload.width) || 0,
              height: Number(payload.height) || 0,
              captured_at: Number(payload.captured_at) || Date.now() / 1000,
              sequence: Number(payload.sequence) || 0,
            })
            setState('streaming')
          }
          if (payload.type === 'lens_state') {
            const next = payload.state === 'unavailable' ? 'unavailable' : 'idle'
            setState(next)
            if (next === 'idle') setFrame(null)
          }
          if (payload.type === 'error') setState('unavailable')
        } catch { /* Ignore malformed advisory frames; the chat stream remains independent. */ }
      }
      socket.onerror = () => { if (!disposed) setState('unavailable') }
      socket.onclose = (event) => {
        if (disposed) return
        setFrame(null)
        setState('idle')
        // Authentication/authorization failures are terminal; transient local
        // bridge restarts and network drops are retried while the run is active.
        if (event.code !== 4400 && event.code !== 4401 && event.code !== 4403) {
          retry = setTimeout(connect, 1200)
        }
      }
    }
    connect()
    return () => {
      disposed = true
      if (retry) clearTimeout(retry)
      socket?.close(1000, 'chat run ended')
      setFrame(null)
    }
  }, [chatId, enabled])

  if (!enabled || !frame || state !== 'streaming') return null
  return (
    <section className="agent-lens-live" aria-label="Agent Lens live guest display">
      <header className="agent-lens-live-head">
        <span className="agent-lens-live-title"><Icon name="monitor" size={15} /> Agent Lens</span>
        <span className="agent-lens-live-status"><i aria-hidden="true" /> LIVE · GUI</span>
        <span className="agent-lens-live-size">{frame.width} × {frame.height}</span>
      </header>
      <div className="agent-lens-live-screen">
        <img src={`data:image/png;base64,${frame.png_base64}`} alt="Live screenshot of the agent's guest desktop" />
      </div>
    </section>
  )
}
