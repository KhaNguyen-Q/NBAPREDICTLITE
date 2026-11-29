import { useEffect, useMemo, useState } from 'react'
import { getTeamMeta } from '../teams'

/** NBA PERSON_ID CDN headshot (never Google). Falls back to initials. */
export function nbaPhotoUrl(personId: number): string {
  return `https://cdn.nba.com/headshots/nba/latest/260x190/${personId}.png`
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
  const resolved = useMemo(() => {
    if (photoUrl) return photoUrl
    if (playerId && playerId > 0) return nbaPhotoUrl(playerId)
    return null
  }, [photoUrl, playerId])
  const [failed, setFailed] = useState(!resolved)

  useEffect(() => {
    setFailed(!resolved)
  }, [resolved])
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
        onError={() => setFailed(true)}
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
