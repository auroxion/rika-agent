import { useEffect, type RefObject } from 'react'
import Lenis from 'lenis'
import { useSettings } from '../store/settings'

let active: Lenis | null = null

/**
 * Smooth scrolling for one scroll container. Only one instance exists at a time,
 * and it is skipped on touch devices and when the user prefers reduced motion.
 */
export function useLenis(wrapper: RefObject<HTMLElement | null>, content: RefObject<HTMLElement | null>): void {
  const enabled = useSettings((s) => s.appearance.smoothScroll)
  useEffect(() => {
    const wrap = wrapper.current
    const inner = content.current
    if (!enabled || !wrap || !inner) return
    if (window.matchMedia('(pointer: coarse), (prefers-reduced-motion: reduce)').matches) return
    active?.destroy()
    const lenis = new Lenis({ wrapper: wrap, content: inner, lerp: 0.08, duration: 1.2, smoothWheel: true })
    active = lenis
    let frame = 0
    const raf = (time: number) => {
      lenis.raf(time)
      frame = requestAnimationFrame(raf)
    }
    frame = requestAnimationFrame(raf)
    return () => {
      cancelAnimationFrame(frame)
      lenis.destroy()
      if (active === lenis) active = null
    }
  }, [enabled, wrapper, content])
}
