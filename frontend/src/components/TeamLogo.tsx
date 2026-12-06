import { useState } from 'react'
import { getTeamMeta, teamLogoUrls } from '../teams'

type Size = 'sm' | 'md' | 'lg'

const SIZE_PX: Record<Size, number> = { sm: 28, md: 36, lg: 48 }

export default function TeamLogo({
  abbr,
  teamId,
  name,
  size = 'md',
  className = '',
}: {
  abbr?: string | null
  teamId?: number | null
  name?: string | null
  size?: Size
  className?: string
}) {
  const meta = getTeamMeta(abbr || teamId, name)
  const px = SIZE_PX[size]
  const sources = teamLogoUrls(meta, px)
  const [idx, setIdx] = useState(0)
  const exhausted = idx >= sources.length

  if (exhausted) {
    return (
      <span
        className={`team-logo fallback ${className}`.trim()}
        style={{
          width: px,
          height: px,
          background: meta.primary,
          color: '#fff',
          fontSize: Math.max(10, px * 0.32),
        }}
        aria-hidden
      >
        {meta.abbr.slice(0, 3)}
      </span>
    )
  }

  return (
    <img
      className={`team-logo ${className}`.trim()}
      src={sources[idx]}
      alt=""
      width={px}
      height={px}
      loading="lazy"
      decoding="async"
      onError={() => setIdx((n) => n + 1)}
    />
  )
}
