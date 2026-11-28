import { useEffect, useState } from 'react'
import { SKELETON_MIN_MS } from '../lib/minDuration'

const BOOT_KEY = 'courtline-boot-seen'

/** Full-page skeleton on first visit / hard reload — always ≥1s when shown. */
export function useBootSplash(minMs = SKELETON_MIN_MS) {
  const [booting, setBooting] = useState(() => {
    if (typeof window === 'undefined') return true
    try {
      return sessionStorage.getItem(BOOT_KEY) !== '1'
    } catch {
      return true
    }
  })

  useEffect(() => {
    if (!booting) return
    const t = window.setTimeout(() => {
      try {
        sessionStorage.setItem(BOOT_KEY, '1')
      } catch {
        // ignore
      }
      setBooting(false)
    }, Math.max(SKELETON_MIN_MS, minMs))
    return () => window.clearTimeout(t)
  }, [booting, minMs])

  return booting
}
