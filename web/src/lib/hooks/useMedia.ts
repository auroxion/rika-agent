import { useSyncExternalStore } from 'react'

export function useMedia(query: string): boolean {
  return useSyncExternalStore(
    (notify) => {
      const list = window.matchMedia(query)
      list.addEventListener('change', notify)
      return () => list.removeEventListener('change', notify)
    },
    () => window.matchMedia(query).matches,
    () => false,
  )
}

export const useIsDesktop = () => useMedia('(min-width: 1024px)')
export const useIsWide = () => useMedia('(min-width: 1280px)')
export const useReducedMotionPref = () => useMedia('(prefers-reduced-motion: reduce)')
export const useCoarsePointer = () => useMedia('(pointer: coarse)')
