import { useEffect, useRef, useState, type ReactNode } from 'react'

/** Fade-in once when the block first enters the viewport; never re-triggers. */
export default function Reveal({
  children,
  className = '',
  as: Tag = 'div',
}: {
  children: ReactNode
  className?: string
  as?: 'div' | 'section' | 'article' | 'header'
}) {
  const ref = useRef<HTMLElement | null>(null)
  const [visible, setVisible] = useState(false)

  useEffect(() => {
    const node = ref.current
    if (!node || visible) return
    if (typeof IntersectionObserver === 'undefined') {
      setVisible(true)
      return
    }
    const obs = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setVisible(true)
          obs.disconnect()
        }
      },
      { threshold: 0.12, rootMargin: '0px 0px -8% 0px' },
    )
    obs.observe(node)
    return () => obs.disconnect()
  }, [visible])

  return (
    <Tag
      ref={ref as never}
      className={`reveal ${visible ? 'reveal-in' : ''} ${className}`.trim()}
    >
      {children}
    </Tag>
  )
}
