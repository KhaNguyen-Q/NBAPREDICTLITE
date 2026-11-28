import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { SAMPLE_PLAYER_PREDICTIONS } from '../data/predictions'
import type { ModelChoice, UpcomingGame } from '../types'
import { getTeamMeta } from '../teams'
import PlayerAvatar from './PlayerAvatar'
import TeamLogo from './TeamLogo'

type Mode = 'players' | 'games'

function gamePath(game: UpcomingGame, model: ModelChoice) {
  return `/game/${encodeURIComponent(game.game_id)}?home=${game.home_team_id}&away=${game.away_team_id}&model=${model}`
}

export default function TopPredictionsWidget({
  games,
  model,
}: {
  games: UpcomingGame[]
  model: ModelChoice
}) {
  const [mode, setMode] = useState<Mode>('players')

  const playerRows = useMemo(() => {
    const first = games[0]
    return SAMPLE_PLAYER_PREDICTIONS.map((p, i) => {
      const g = games[i % Math.max(games.length, 1)] || first
      return {
        ...p,
        gameId: g?.game_id,
        homeTeamId: g?.home_team_id,
        awayTeamId: g?.away_team_id,
      }
    })
  }, [games])

  const gameRows = useMemo(() => games.slice(0, 5), [games])

  return (
    <section className="rail-card widget-card predictions-widget" aria-label="Top Predictions">
      <div className="widget-head">
        <h2>Top Predictions</h2>
        <div className="seg-toggle" role="tablist" aria-label="Prediction type">
          <button
            type="button"
            role="tab"
            className={mode === 'players' ? 'seg active' : 'seg'}
            aria-selected={mode === 'players'}
            onClick={() => setMode('players')}
          >
            Players
          </button>
          <button
            type="button"
            role="tab"
            className={mode === 'games' ? 'seg active' : 'seg'}
            aria-selected={mode === 'games'}
            onClick={() => setMode('games')}
          >
            Games
          </button>
        </div>
      </div>

      {mode === 'players' ? (
        <ul className="pred-list">
          {playerRows.map((row, idx) => {
            const to =
              row.gameId && row.homeTeamId && row.awayTeamId
                ? `/game/${encodeURIComponent(row.gameId)}?home=${row.homeTeamId}&away=${row.awayTeamId}&model=${model}`
                : '/'
            return (
              <li key={row.id}>
                <Link className="pred-row" to={to}>
                  <span className="pred-rank">{idx + 1}</span>
                  <div className="pred-body">
                    <p className="pred-name">{row.playerName}</p>
                    <p className="pred-stat">{row.statLine}</p>
                    <div className="ou-pills" onClick={(e) => e.preventDefault()}>
                      <span className="ou-pill">{row.overOdds}</span>
                      <span className="ou-pill">{row.underOdds}</span>
                    </div>
                  </div>
                  <PlayerAvatar
                    name={row.playerName}
                    teamAbbr={row.teamAbbr}
                    playerId={row.playerId}
                    size={48}
                  />
                </Link>
              </li>
            )
          })}
        </ul>
      ) : gameRows.length === 0 ? (
        <p className="status">No upcoming games for game picks.</p>
      ) : (
        <ul className="pred-list">
          {gameRows.map((game, idx) => {
            const away = getTeamMeta(game.away_team_abbr || game.away_team_id)
            const home = getTeamMeta(game.home_team_abbr || game.home_team_id)
            const leanAway = idx % 2 === 0
            const lean = leanAway ? away : home
            const edge = 52 + ((idx * 3) % 10)
            return (
              <li key={game.game_id}>
                <Link className="pred-row" to={gamePath(game, model)}>
                  <span className="pred-rank">{idx + 1}</span>
                  <div className="pred-body">
                    <p className="pred-name">
                      {away.abbr} @ {home.abbr}
                    </p>
                    <p className="pred-stat">
                      Lean {lean.abbr} · {edge}%
                    </p>
                    <div className="ou-pills" onClick={(e) => e.preventDefault()}>
                      <span className="ou-pill">ML {leanAway ? '-120' : '+110'}</span>
                      <span className="ou-pill">ML {leanAway ? '+100' : '-130'}</span>
                    </div>
                  </div>
                  <span className="pred-logos">
                    <TeamLogo abbr={away.abbr} teamId={away.teamId} size="sm" />
                    <TeamLogo abbr={home.abbr} teamId={home.teamId} size="sm" />
                  </span>
                </Link>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
