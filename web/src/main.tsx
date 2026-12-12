import '@fontsource-variable/fraunces'
import '@fontsource-variable/hanken-grotesk'
import '@fontsource-variable/jetbrains-mono'
import './styles/index.css'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { App } from './App'
import { BridgeGate } from './components/bridge/BridgeGate'
import { isDesktopShell, setDesktopEndpoint } from './lib/desktop'

const container = document.getElementById('root')
if (!container) throw new Error('Missing #root element')

/**
 * In the desktop shell the runtime is a sidecar whose port and token can change
 * between launches, and again after a restart, so the page asks the shell rather
 * than trusting the value it was created with.
 */
async function liveEndpoint(): Promise<void> {
  if (!isDesktopShell()) return
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    const endpoint = await invoke<[string, string] | null>('bridge_endpoint')
    if (endpoint) setDesktopEndpoint({ baseUrl: endpoint[0], token: endpoint[1] })
  } catch {
    /* the shell answers this on load; a failure leaves the injected value */
  }
}

void liveEndpoint().finally(() => {
  createRoot(container).render(
    <StrictMode>
      <BrowserRouter>
        <BridgeGate>
          <App />
        </BridgeGate>
      </BrowserRouter>
    </StrictMode>,
  )
})
