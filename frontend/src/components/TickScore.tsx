import { useEffect, useRef, useState } from 'react'

/** Digit tick/roll when the score changes, then settle on the new value. */
export default function TickScore({
  value,
  placeholder = '·',
  className = 'score-num',
}: {
  value?: number | null
  placeholder?: string
  className?: string
}) {
  const [display, setDisplay] = useState<number | null>(value ?? null)
  const [rolling, setRolling] = useState(false)
  const prev = useRef<number | null>(value ?? null)

  useEffect(() => {
    if (value == null || Number.isNaN(value)) {
      setDisplay(null)
      prev.current = null
      return
    }
    if (prev.current === value) {
      setDisplay(value)
      return
    }
    const from = prev.current
    prev.current = value
    if (from == null) {
      setDisplay(value)
      return
    }
    setRolling(true)
    setDisplay(from)
    const settle = window.setTimeout(() => {
      setDisplay(value)
      setRolling(false)
    }, 420)
    return () => window.clearTimeout(settle)
  }, [value])

  if (display == null) {
    return (
      <span className={className} aria-hidden>
        {placeholder}
      </span>
    )
  }

  return (
    <span className={`${className}${rolling ? ' tick-rolling' : ''}`} aria-label={String(display)}>
      <span className="tick-digit" key={rolling ? `roll-${display}-${value}` : `set-${display}`}>
        {display}
      </span>
    </span>
  )
}
