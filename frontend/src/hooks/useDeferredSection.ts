import { useEffect, useState } from 'react'
import { SKELETON_MIN_MS, waitMs } from '../lib/minDuration'

/**
 * Section shows skeleton until BOTH:
 * - data is ready (or failed), and
 * - at least `minMs` has elapsed since mount/reset.
 * Sections unlock independently for staggered reveal.
 */
export function useDeferredSection(ready: boolean, minMs = SKELETON_MIN_MS) {
  const [elapsed, setElapsed] = useState(false)

  useEffect(() => {
    let cancelled = false
    setElapsed(false)
    waitMs(minMs).then(() => {
      if (!cancelled) setElapsed(true)
    })
    return () => {
      cancelled = true
    }
  }, [minMs])

  return ready && elapsed
}
