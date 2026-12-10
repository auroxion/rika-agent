import { useEffect, type RefObject } from 'react'

export function useClickOutside(ref: RefObject<HTMLElement | null>, active: boolean, onOutside: () => void): void {
  useEffect(() => {
    if (!active) return
    const handler = (event: PointerEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) onOutside()
    }
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onOutside()
    }
    document.addEventListener('pointerdown', handler)
    document.addEventListener('keydown', key)
    return () => {
      document.removeEventListener('pointerdown', handler)
      document.removeEventListener('keydown', key)
    }
  }, [ref, active, onOutside])
}
