import { useMemo } from 'react'
import { buildH2HRows, teamStatBag } from '../lib/h2hStats'
import type { PlayerProjection } from '../types'
import TeamLogo from './TeamLogo'

export default function HeadToHeadCompare({
  awayAbbr,
  homeAbbr,
  awayTeamId,
  homeTeamId,
  awayName,
  homeName,
  awayPlayers,
  homePlayers,
  awayTotals,
  homeTotals,
  awayScore,
  homeScore,
  statusLabel,
}: {
  awayAbbr: string
  homeAbbr: string
  awayTeamId?: number
  homeTeamId?: number
  awayName?: string
  homeName?: string
  awayPlayers: PlayerProjection[]
  homePlayers: PlayerProjection[]
  awayTotals?: Record<string, unknown> | null
  homeTotals?: Record<string, unknown> | null
  awayScore?: number | null
  homeScore?: number | null
  statusLabel?: string
}) {
  const awayBag = useMemo(
    () => teamStatBag(awayPlayers, awayAbbr, awayTotals),
    [awayPlayers, awayAbbr, awayTotals],
  )
  const homeBag = useMemo(
    () => teamStatBag(homePlayers, homeAbbr, homeTotals),
    [homePlayers, homeAbbr, homeTotals],
  )
  const rows = useMemo(() => buildH2HRows(awayBag, homeBag), [awayBag, homeBag])
  const shooting = rows.filter((r) => r.group === 'shooting')
  const team = rows.filter((r) => r.group === 'team')

  const projectedAwayPts = useMemo(() => {
    const n = Number(
      awayBag.projected_points ?? awayBag.points ?? awayBag.pts,
    )
    return Number.isFinite(n) ? Math.round(n) : null
  }, [awayBag])
  const projectedHomePts = useMemo(() => {
    const n = Number(
      homeBag.projected_points ?? homeBag.points ?? homeBag.pts,
    )
    return Number.isFinite(n) ? Math.round(n) : null
  }, [homeBag])

  if (!rows.length) {
    return <p className="muted">Not enough stats to compare teams.</p>
  }

  const displayAwayScore = awayScore != null ? awayScore : projectedAwayPts
  const displayHomeScore = homeScore != null ? homeScore : projectedHomePts
  const status =
    statusLabel ||
    (awayScore != null || homeScore != null ? 'Compare' : 'Projected')

  return (
    <div className="h2h-compare panel wide">
      <header className="h2h-scorebar" aria-label="Matchup header">
        <div className="h2h-side away">
          <TeamLogo abbr={awayAbbr} teamId={awayTeamId} name={awayName} size="md" />
          <span className="h2h-score">
            {displayAwayScore != null ? displayAwayScore : '—'}
          </span>
        </div>
        <p className="h2h-status">{status}</p>
        <div className="h2h-side home">
          <span className="h2h-score">
            {displayHomeScore != null ? displayHomeScore : '—'}
          </span>
          <TeamLogo abbr={homeAbbr} teamId={homeTeamId} name={homeName} size="md" />
        </div>
      </header>

      {shooting.length > 0 && (
        <ul className="h2h-rows" aria-label="Shooting">
          {shooting.map((row) => (
            <li key={row.id} className="h2h-row">
              <span className="h2h-val away">{row.away}</span>
              <span className="h2h-label">{row.label}</span>
              <span className="h2h-val home">{row.home}</span>
            </li>
          ))}
        </ul>
      )}

      {shooting.length > 0 && team.length > 0 ? <div className="h2h-divider" /> : null}

      {team.length > 0 && (
        <ul className="h2h-rows" aria-label="Team stats">
          {team.map((row) => (
            <li key={row.id} className="h2h-row">
              <span className="h2h-val away">{row.away}</span>
              <span className="h2h-label">{row.label}</span>
              <span className="h2h-val home">{row.home}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
