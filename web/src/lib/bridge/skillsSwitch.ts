import { useCallback } from 'react'
import { useSettings } from '../store/settings'
import { bridgeConfig } from './config'
import { useBridgeSettings } from './settings'

/**
 * The skills switch, from the one place that decides it.
 *
 * With a bridge connected this is the runtime's own setting: the bridge reads the
 * same key before it puts a catalog, a skill tool or an inlined skill in front of
 * the model, so turning it off here turns it off everywhere. Without a bridge the
 * local setting stands in, so the surface behaves the same way offline.
 */
export function useSkillsSwitch(): {
  enabled: boolean
  saving: boolean
  error?: string
  setEnabled: (next: boolean) => Promise<void>
} {
  const config = bridgeConfig()
  const local = useSettings((s) => s.skills.enabled)
  const patch = useSettings((s) => s.patch)
  const { values, status, saving, error, save } = useBridgeSettings(['skills.enabled'])
  const bridged = values['skills.enabled']
  const enabled = config && status === 'ready' && typeof bridged === 'boolean' ? bridged : local
  const setEnabled = useCallback(
    async (next: boolean) => {
      if (config) await save({ 'skills.enabled': next })
      else patch('skills', { enabled: next })
    },
    [config, patch, save],
  )
  return { enabled, saving, error: config ? error : undefined, setEnabled }
}
