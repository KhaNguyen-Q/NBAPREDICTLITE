import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { fetchPredictSlate } from '../api'
import { SAMPLE_PLAYER_PREDICTIONS } from '../data/predictions'
import { formatPct } from '../format'
import {
  gameRowsFromSlate,
  matchSamplePlayersToSlate,
  playerRowsFromSlate,
  type GameFeedRow,
  type PlayerFeedRow,
  type SlatePredictionResponse,
} from '../lib/topPredictions'
import type { ModelChoice, UpcomingGame } from '../types'
import { getTeamMeta } from '../teams'
import PlayerAvatar from './PlayerAvatar'
import TeamLogo from './TeamLogo'

type Mode = 'players' | 'games'

function gamePath(gameId: string, homeTeamId: number, awayTeamId: number, model: ModelChoice) {
  return `/game/${encodeURIComponent(gameId)}?home=${homeTeamId}&away=${awayTeamId}&model=${model}`
}

function moneylineLabel(value: number | string | null | undefined): string | null {
  if (value == null || value === '') return null
  const n = typeof value === 'number' ? value : Number(value)
  if (Number.isFinite(n)) return n > 0 ? `+${Math.round(n)}` : String(Math.round(n))
  return String(value)
}

export default function TopPredictionsWidget({
  games,
  model,
}: {
  games: UpcomingGame[]
  model: ModelChoice
}) {
  const [mode, setMode] = useState<Mode>('players')
  const [slate, setSlate] = useState<SlatePredictionResponse | null>(null)
  const [slateStatus, setSlateStatus] = useState<'loading' | 'ready' | 'error'>('loading')

  useEffect(() => {
    const controller = new AbortController()
    setSlateStatus('loading')
    fetchPredictSlate(model, 20, { signal: controller.signal })
      .then((payload) => {
        setSlate(payload)
        setSlateStatus('ready')
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setSlate(null)
        setSlateStatus('error')
        console.warn('Top Predictions slate failed', err)
      })
    return () => controller.abort()
  }, [model])

  const realPlayers = useMemo(() => playerRowsFromSlate(slate), [slate])
  const samplePlayers = useMemo(
    () => matchSamplePlayersToSlate(SAMPLE_PLAYER_PREDICTIONS, games),
    [games],
  )
  const usingSample = realPlayers.length === 0 && slateStatus !== 'loading'
  const playerRows: PlayerFeedRow[] = usingSample ? samplePlayers : realPlayers
  const gameRows: GameFeedRow[] = useMemo(
    () => gameRowsFromSlate(slateStatus === 'ready' ? slate : null, games),
    [slate, slateStatus, games],
  )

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
      {usingSample && playerRows.length > 0 && mode === 'players' ? (
        <p className="sample-banner" role="status">
          Sample — players whose team is on tonight’s slate, not a live model feed.
        </p>
      ) : null}

      {mode === 'players' ? (
        slateStatus === 'loading' && realPlayers.length === 0 ? (
          <p className="status">Loading player projections…</p>
        ) : playerRows.length === 0 ? (
          <p className="status">No player projections for the current slate.</p>
        ) : (
          <ul className="pred-list">
            {playerRows.map((row) => (
              <li key={row.id}>
                <Link
                  className="pred-row pred-row-compact"
                  to={gamePath(row.gameId, row.homeTeamId, row.awayTeamId, model)}
                >
                  <PlayerAvatar
                    name={row.playerName}
                    teamAbbr={row.teamAbbr}
                    playerId={row.playerId}
                    size={40}
                  />
                  <div className="pred-body">
                    <p className="pred-name">{row.playerName}</p>
                    <p className="pred-line">
                      {row.line}
                      {row.confidencePct != null ? ` · ${Math.round(row.confidencePct)}% conf` : ''}
                    </p>
                    {row.sample && row.overOdds && row.underOdds ? (
                      <div className="ou-pills">
                        <span className={row.lean === 'over' ? 'ou-pill lean' : 'ou-pill dim'}>
                          {row.overOdds}
                        </span>
                        <span className={row.lean === 'under' ? 'ou-pill lean' : 'ou-pill dim'}>
                          {row.underOdds}
                        </span>
                      </div>
                    ) : (
                      <p className="pred-sub">
                        {getTeamMeta(row.awayTeamId).abbr} @ {getTeamMeta(row.homeTeamId).abbr}
                      </p>
                    )}
                  </div>
                </Link>
              </li>
            ))}
          </ul>
        )
      ) : gameRows.length === 0 ? (
        <p className="status">No upcoming games for game picks.</p>
      ) : (
        <ul className="pred-list">
          {gameRows.map((row) => {
            const away = getTeamMeta(row.awayAbbr || row.awayTeamId)
            const home = getTeamMeta(row.homeAbbr || row.homeTeamId)
            const favorite = row.moneylineAbbr
              ? getTeamMeta(row.moneylineAbbr)
              : null
            const favMl =
              favorite && favorite.abbr === home.abbr
                ? moneylineLabel(row.homeFairMoneyline)
                : favorite
                  ? moneylineLabel(row.awayFairMoneyline)
                  : null
            const edge =
              row.homeWinProbability != null && row.awayWinProbability != null
                ? Math.max(row.homeWinProbability, row.awayWinProbability)
                : null
            return (
              <li key={row.gameId}>
                <Link
                  className="pred-row pred-row-compact"
                  to={gamePath(row.gameId, row.homeTeamId, row.awayTeamId, model)}
                >
                  <span className="pred-logos">
                    <TeamLogo abbr={away.abbr} teamId={away.teamId} size="sm" />
                    <TeamLogo abbr={home.abbr} teamId={home.teamId} size="sm" />
                  </span>
                  <div className="pred-body">
                    <p className="pred-name">
                      {away.abbr} @ {home.abbr}
                    </p>
                    <p className="pred-line">
                      {row.projectedTotal != null
                        ? `${row.projectedTotal.toFixed(1)} total`
                        : 'Projected total unavailable'}
                      {row.homePoints != null && row.awayPoints != null
                        ? ` · ${away.abbr} ${row.awayPoints.toFixed(0)}, ${home.abbr} ${row.homePoints.toFixed(0)}`
                        : ''}
                    </p>
                    <p className="pred-sub">
                      {edge != null && favorite
                        ? `${formatPct(edge, 1)} ${favorite.abbr}`
                        : 'Win probability unavailable'}
                      {favMl ? ` · ML ${favMl}` : ''}
                    </p>
                  </div>
                </Link>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
