import { useEffect, useMemo, useState } from 'react'
import { getTeamMeta } from '../teams'

/** NBA PERSON_ID CDN headshot (never Google). Falls back to initials. */
export function nbaPhotoUrl(personId: number): string {
  return `https://cdn.nba.com/headshots/nba/latest/260x190/${personId}.png`
}

function nbaPhotoFallbacks(personId: number, preferred?: string | null): string[] {
  const urls = [
    preferred || '',
    nbaPhotoUrl(personId),
    `https://ak-static.cms.nba.com/wp-content/uploads/headshots/nba/latest/260x190/${personId}.png`,
  ]
  return [...new Set(urls.filter(Boolean))]
}

export default function PlayerPhoto({
  name,
  teamAbbr,
  playerId,
  photoUrl,
  size = 44,
}: {
  name: string
  teamAbbr?: string
  /** NBA PERSON_ID — preferred when photoUrl not provided */
  playerId?: number
  /** Backend-resolved URL (preferred) */
  photoUrl?: string | null
  size?: number
}) {
  const meta = getTeamMeta(teamAbbr)
  const candidates = useMemo(() => {
    if (playerId && playerId > 0) return nbaPhotoFallbacks(playerId, photoUrl)
    return photoUrl ? [photoUrl] : []
  }, [photoUrl, playerId])
  const [idx, setIdx] = useState(0)
  const resolved = candidates[idx] || null
  const [failed, setFailed] = useState(candidates.length === 0)

  useEffect(() => {
    setIdx(0)
    setFailed(candidates.length === 0)
  }, [candidates])
  const initials = name
    .split(/\s+/)
    .map((p) => p[0])
    .join('')
    .slice(0, 2)
    .toUpperCase()

  if (!failed && resolved) {
    return (
      <img
        className="player-avatar"
        src={resolved}
        alt=""
        width={size}
        height={size}
        loading="lazy"
        referrerPolicy="no-referrer"
        onError={() => {
          if (idx + 1 < candidates.length) setIdx((v) => v + 1)
          else setFailed(true)
        }}
      />
    )
  }

  return (
    <span
      className="player-avatar fallback"
      style={{ width: size, height: size, background: meta.primary, fontSize: size * 0.32 }}
      aria-hidden
    >
      {initials || meta.abbr.slice(0, 2)}
    </span>
  )
}
