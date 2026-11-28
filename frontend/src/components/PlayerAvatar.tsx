import { useState } from 'react'
import { getTeamMeta } from '../teams'

export default function PlayerAvatar({
  name,
  teamAbbr,
  playerId,
  size = 44,
}: {
  name: string
  teamAbbr?: string
  playerId?: number
  size?: number
}) {
  const meta = getTeamMeta(teamAbbr)
  const [failed, setFailed] = useState(!playerId)
  const initials = name
    .split(/\s+/)
    .map((p) => p[0])
    .join('')
    .slice(0, 2)
    .toUpperCase()

  if (!failed && playerId) {
    return (
      <img
        className="player-avatar"
        src={`https://a.espncdn.com/i/headshots/nba/players/full/${playerId}.png`}
        alt=""
        width={size}
        height={size}
        loading="lazy"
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
