import { useEffect, useState } from 'react'

/** Returns `value` after it has stopped changing for `delay` ms. The timer is cleared on every change. */
export function useDebounce<T>(value: T, delay: number): T {
  const [debounced, setDebounced] = useState<T>(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return debounced
}
