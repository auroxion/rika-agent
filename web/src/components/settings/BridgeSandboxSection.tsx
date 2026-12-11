import { useEffect, useState } from 'react'
import { bridgeConfig } from '../../lib/bridge/config'
import { useBridgeSettings } from '../../lib/bridge/settings'
import { Notice, Panel, Row } from './controls'

/**
 * The sandbox as this runtime actually runs it. The local panel describes a
 * command allowlist, a machine-access mode and a network switch; none of those
 * exist in the bridge, which runs the sandbox as a container with one image.
 * Offering them here would be a control that saves nothing, so this panel shows
 * the setting the runtime reads and says what it does not honour.
 */
export function BridgeSandboxSection() {
  const { values, status, error, save, saving } = useBridgeSettings(['computer.sandbox_image'])
  const image = typeof values['computer.sandbox_image'] === 'string' ? (values['computer.sandbox_image'] as string) : ''
  const [draft, setDraft] = useState<string | null>(null)

  useEffect(() => {
    if (status === 'ready' && draft === null) setDraft(image)
  }, [status, image, draft])

  return (
    <Panel
      title="Sandbox"
      intro="The container every chat runs its commands in. The image is the one setting this runtime reads."
    >
      <Notice tone="warn">
        Command allowlists, machine access and the network switch are not part of this runtime: the sandbox is a
        container, so a command it runs has the container's access, not a fenced subset. Those controls live in the
        local panel and are not enforced here.
      </Notice>
      <Row title="Container image" hint="Leave empty to use the image the runtime ships with.">
        <div className="field">
          <input
            id="bridge-sandbox-image"
            aria-label="Container image"
            className="input mono"
            spellCheck={false}
            placeholder="the runtime default"
            disabled={status !== 'ready' || saving}
            value={draft ?? ''}
            onChange={(event) => setDraft(event.target.value)}
            onBlur={() => {
              if (draft === null) return
              void save({ 'computer.sandbox_image': draft.trim() })
            }}
          />
        </div>
      </Row>
      {error && <Notice tone="warn">{error}</Notice>}
      <Notice>
        Virtual hardware settings such as the KVM mode are ignored: a container runs on the host kernel, so there is no
        virtual hardware to accelerate. The bridge reports that itself rather than pretending the setting applies.
      </Notice>
      {!bridgeConfig() && <Notice tone="warn">This panel needs a running bridge.</Notice>}
    </Panel>
  )
}
