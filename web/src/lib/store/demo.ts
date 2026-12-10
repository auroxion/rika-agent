/**
 * Everything that only exists because the backend is a local simulation.
 * When a real backend replaces `LocalApiClient`, delete this file, the
 * `DemoSection` component and its entry in the settings navigation.
 */
import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import type { SimulationOptions } from '../api/types'

interface DemoState {
  replySpeed: SimulationOptions['speed']
  simulateFailures: boolean
  set: <K extends 'replySpeed' | 'simulateFailures'>(key: K, value: DemoState[K]) => void
}

export const useDemo = create<DemoState>()(
  persist(
    (set) => ({
      replySpeed: 'natural',
      simulateFailures: false,
      set: (key, value) => set({ [key]: value } as Partial<DemoState>),
    }),
    {
      name: 'relay.demo',
      version: 1,
      partialize: ({ replySpeed, simulateFailures }) => ({ replySpeed, simulateFailures }),
    },
  ),
)

export function demoSimulation(): SimulationOptions {
  const { simulateFailures, replySpeed } = useDemo.getState()
  return { failures: simulateFailures, speed: replySpeed }
}
