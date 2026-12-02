import { useEffect, useMemo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { defaultModel, getApiBaseUrl, predictTeam } from '../api'
import AppShell from '../components/AppShell'
import LatestNewsWidget from '../components/LatestNewsWidget'
import PageSkeleton from '../components/PageSkeleton'
import PlayerPhoto from '../components/PlayerPhoto'
import StandingsWidget from '../components/StandingsWidget'
import TeamLogo from '../components/TeamLogo'
import { confidenceBand, formatNumber, formatPct } from '../format'
import {
  boxScoreCell,
  formatPlayerName,
  playerPosition,
  resolveBoxScoreColumns,
} from '../lib/boxScore'
import { withMinDuration } from '../lib/minDuration'
import { displayTeamName, getTeamMeta } from '../teams'
import type {
  ExplainBlock,
  Headline,
  ModelChoice,
  TeamPredictionResponse,
  TeamProjectionBlock,
} from '../types'

/** Safe React text: never render raw objects (fixes white-screen on nested advisory fields). */
function displayText(value: unknown, fallback = ''): string {
  if (value == null) return fallback
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    return String(value)
  }
  if (Array.isArray(value)) {
    return value.map((v) => displayText(v)).filter(Boolean).join(', ')
  }
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value)
    } catch {
      return fallback || '—'
    }
  }
  return fallback
}

function formatContextAdjustment(value: unknown): string {
  if (value == null || value === '') return ''
  if (typeof value === 'string') return value
  if (typeof value === 'object' && !Array.isArray(value)) {
    const obj = value as Record<string, unknown>
    const parts: string[] = []
    if ('absence_redistribution' in obj) {
      parts.push(
        obj.absence_redistribution ? 'absence redistribution on' : 'absence redistribution off',
      )
    }
    const factors = obj.opponent_factors
    if (factors && typeof factors === 'object' && !Array.isArray(factors)) {
      const src = (factors as Record<string, unknown>).source
      parts.push(src ? `opponent factors (${displayText(src)})` : 'opponent factors')
    }
    if (parts.length) return parts.join(' · ')
  }
  return displayText(value)
}

function ExplainTable({ title, block }: { title: string; block?: ExplainBlock }) {
  if (!block?.available) {
    return (
      <div className="panel">
        <h3>{title}</h3>
        <p className="muted">{block?.detail || 'No explanation available'}</p>
      </div>
    )
  }

  const rows = (block.top_features || []).slice(0, 8)
  return (
    <div className="panel">
      <h3>{title}</h3>
      <p className="muted">
        {block.method || 'explain'} · from explanation {formatPct(block.probability_from_explanation, 2)}
      </p>
      {rows.length === 0 ? (
        <p className="muted">No top features returned.</p>
      ) : (
        <table className="data-table">
          <thead>
            <tr>
              <th>Feature</th>
              <th>Impact</th>
              <th>Dir</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={String(row.feature)}>
                <td>{String(row.feature)}</td>
                <td>{formatNumber(row.impact_pct, 2)}%</td>
                <td className={row.direction === 'up' ? 'pos' : 'neg'}>
                  {String(row.direction || '—')}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

function injuryBadge(player: {
  availability?: string
  injury_status?: string
}): string | null {
  const status = displayText(player.injury_status || player.availability).trim()
  if (!status) return null
  const lower = status.toLowerCase()
  if (lower === 'available' || lower === 'active') return null
  return status
}

function PlayerTable({
  title,
  block,
}: {
  title: string
  block?: TeamProjectionBlock
}) {
  const players = block?.players || []
  const columns = resolveBoxScoreColumns(players)
  const contextLine = formatContextAdjustment(block?.context_adjustment)
  return (
    <div className="panel wide boxscore-panel">
      <div className="boxscore-head">
        <h3>{title}</h3>
        {block?.projection_method != null && (
          <p className="muted boxscore-meta">{displayText(block.projection_method)}</p>
        )}
      </div>
      {contextLine ? <p className="muted boxscore-meta">Context: {contextLine}</p> : null}
      {block?.coverage_note != null && (
        <p className="note">{displayText(block.coverage_note)}</p>
      )}
      {players.length === 0 ? (
        <p className="muted">No player projections for this side.</p>
      ) : (
        <div className="table-scroll">
          <table className="boxscore-table">
            <thead>
              <tr>
                {columns.map((col) => (
                  <th
                    key={col.id}
                    className={col.align === 'right' ? 'num' : 'player-col'}
                    scope="col"
                  >
                    {col.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {players.map((player, idx) => {
                const name = formatPlayerName(player.player_name)
                const pos = playerPosition(player)
                const badge = injuryBadge(player)
                return (
                  <tr key={`${player.player_id || name}-${idx}`}>
                    {columns.map((col) => {
                      if (col.id === 'player') {
                        return (
                          <td key={col.id} className="player-col">
                            <span className="player-cell">
                              <PlayerPhoto
                                name={name === '—' ? 'Player' : name}
                                playerId={
                                  typeof player.player_id === 'number'
                                    ? player.player_id
                                    : undefined
                                }
                                photoUrl={
                                  typeof player.photo_url === 'string'
                                    ? player.photo_url
                                    : undefined
                                }
                                size={28}
                              />
                              <span className="player-identity">
                                <span className="player-name">{name}</span>
                                {pos ? (
                                  <span className="player-pos"> · {pos}</span>
                                ) : null}
                                {badge ? (
                                  <span className="player-injury">{badge}</span>
                                ) : null}
                              </span>
                            </span>
                          </td>
                        )
                      }
                      return (
                        <td key={col.id} className="num">
                          {boxScoreCell(player, col.id)}
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function formatHeadlineWhen(raw: unknown): string {
  const text = displayText(raw).trim()
  if (!text) return ''
  const parsed = new Date(text)
  if (Number.isNaN(parsed.getTime())) return text
  return parsed.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  })
}

function GameHeadlines({ items }: { items: Headline[] }) {
  if (!items.length) return null
  return (
    <div className="game-headlines">
      <h3>Recent headlines</h3>
      <ul className="game-headline-list">
        {items.map((h, idx) => {
          const title = displayText(h.title, 'Headline')
          const source = h.source != null ? displayText(h.source) : ''
          const when = formatHeadlineWhen(h.published_at)
          const meta = [source, when].filter(Boolean).join(' · ')
          const quote = h.quote != null ? displayText(h.quote).trim() : ''
          const showQuote = Boolean(quote) && quote.toLowerCase() !== title.toLowerCase()
          const body = (
            <>
              <p className="game-headline-title">{title}</p>
              {meta ? <p className="game-headline-meta">{meta}</p> : null}
              {showQuote ? <p className="muted quote">{quote}</p> : null}
            </>
          )
          return (
            <li key={`${title}-${idx}`}>
              {h.url ? (
                <a
                  className="game-headline-row"
                  href={h.url}
                  target="_blank"
                  rel="noreferrer"
                >
                  {body}
                </a>
              ) : (
                <div className="game-headline-row static">{body}</div>
              )}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

export default function GameDetail() {
  const { gameId = '' } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const homeId = Number(searchParams.get('home'))
  const awayId = Number(searchParams.get('away'))
  const model = (searchParams.get('model') as ModelChoice) || defaultModel()

  const [result, setResult] = useState<TeamPredictionResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)

  const validIds = Number.isFinite(homeId) && Number.isFinite(awayId) && homeId > 0 && awayId > 0

  useEffect(() => {
    if (!validIds || !gameId) {
      setLoading(false)
      setError('Missing game or team ids in the URL.')
      return
    }

    let cancelled = false
    setLoading(true)
    withMinDuration(
      predictTeam({
        home_team_id: homeId,
        away_team_id: awayId,
        game_id: gameId,
        model,
        include_player_projection: true,
        include_headlines: true,
      }),
    )
      .then((payload) => {
        if (!cancelled) {
          setResult(payload)
          setError(null)
        }
      })
      .catch((err: Error) => {
        if (!cancelled) {
          setResult(null)
          setError(err.message || 'Prediction failed')
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [gameId, homeId, awayId, model, validIds])

  const report = result?.probability_report
  const game = result?.game
  const advisory = result?.advisory

  const away = getTeamMeta(awayId, game?.away_team_name)
  const home = getTeamMeta(homeId, game?.home_team_name)

  const summary = useMemo(() => {
    if (!report || !game) return null
    const homeProb = Number(report.home_win_probability)
    const awayProb = Number(report.away_win_probability)
    const favoredHome = homeProb >= awayProb
    const winProb = Math.max(homeProb, awayProb)
    return {
      favored: favoredHome ? game.home_team_name || displayTeamName(home) : game.away_team_name || displayTeamName(away),
      winProb,
      band: confidenceBand(winProb),
      edge: Math.abs(homeProb - awayProb),
    }
  }, [report, game, home, away])

  function onModelChange(next: ModelChoice) {
    const nextParams = new URLSearchParams(searchParams)
    nextParams.set('model', next)
    setSearchParams(nextParams)
  }

  const rightRail = (
    <>
      <div className="rail-card rail-card-compact">
        <h2>Model</h2>
        <label className="field">
          <span>Prediction model</span>
          <select value={model} onChange={(e) => onModelChange(e.target.value as ModelChoice)}>
            <option value="champion">Champion</option>
            <option value="tree">Tree</option>
            <option value="baseline">Baseline</option>
          </select>
        </label>
        {summary && (
          <p className="rail-meta">
            Edge {summary.band} · {formatPct(summary.edge)} · {summary.favored}
          </p>
        )}
        <p className="rail-meta">
          ID {gameId}
          {game?.feature_as_of_date ? ` · features ${game.feature_as_of_date}` : ''}
        </p>
        <p className="rail-meta">API {getApiBaseUrl()}</p>
      </div>
      <StandingsWidget />
      <LatestNewsWidget />
    </>
  )

  if (loading) {
    return <PageSkeleton variant="detail" />
  }

  return (
    <AppShell rightRail={rightRail}>
      <div className="feed detail-feed">
        <nav className="crumb">
          <Link to="/">← Slate</Link>
        </nav>

        <header className="match-header">
          <p className="eyebrow">{game?.game_date || 'Scheduled game'}</p>
          <div className="match-teams">
            <div className="match-side">
              <TeamLogo abbr={away.abbr} teamId={away.teamId} name={game?.away_team_name} size="lg" />
              <div>
                <p className="match-abbr">{away.abbr}</p>
                <h1>{game?.away_team_name || displayTeamName(away)}</h1>
              </div>
            </div>
            <span className="at">@</span>
            <div className="match-side">
              <TeamLogo abbr={home.abbr} teamId={home.teamId} name={game?.home_team_name} size="lg" />
              <div>
                <p className="match-abbr">{home.abbr}</p>
                <h1>{game?.home_team_name || displayTeamName(home)}</h1>
              </div>
            </div>
          </div>
          <p className="lede">Game {gameId}</p>
        </header>

        {error && <p className="status error">{error}</p>}

        {!error && report && game && (
          <>
            <section className="prob-grid" aria-label="Win probabilities">
              <article className="prob-card" style={{ borderTop: `3px solid ${home.primary}` }}>
                <p className="prob-label">Home win · {home.abbr}</p>
                <p className="prob-value">{formatPct(report.home_win_probability)}</p>
                <p className="muted">Fair ML {String(report.home_fair_moneyline ?? 'N/A')}</p>
              </article>
              <article className="prob-card" style={{ borderTop: `3px solid ${away.primary}` }}>
                <p className="prob-label">Away win · {away.abbr}</p>
                <p className="prob-value">{formatPct(report.away_win_probability)}</p>
                <p className="muted">Fair ML {String(report.away_fair_moneyline ?? 'N/A')}</p>
              </article>
              <article className="prob-card accent">
                <p className="prob-label">Confidence</p>
                <p className="prob-value">{summary ? formatPct(summary.winProb) : '—'}</p>
                <p className="muted">
                  {summary
                    ? `${summary.band} on ${summary.favored} · edge ${formatPct(summary.edge)}`
                    : '—'}
                </p>
              </article>
            </section>

            {report.home_win_ci_low != null && report.home_win_ci_high != null && (
              <p className="muted ci-line">
                Home win CI {formatPct(report.home_win_ci_low)} – {formatPct(report.home_win_ci_high)}
                {report.model_spread_std != null
                  ? ` (spread σ ${formatNumber(report.model_spread_std, 3)})`
                  : ''}
              </p>
            )}

            {advisory && (
              <section className="brief" aria-label="Advisory brief">
                <h2>Game brief</h2>
                <p className="narrative">{displayText(advisory.narrative, 'No narrative available.')}</p>

                {!!advisory.confidence_drivers?.length && (
                  <div className="drivers">
                    <h3>Confidence drivers</h3>
                    <ul>
                      {advisory.confidence_drivers.map((driver, idx) => {
                        const factor = displayText(driver.factor, `Driver ${idx + 1}`)
                        const impact = displayText(driver.impact)
                        const detail = displayText(driver.detail)
                        return (
                          <li key={`${factor}-${idx}`}>
                            <strong>{factor}</strong>
                            {impact ? ` · ${impact}` : ''}
                            {detail ? ` — ${detail}` : ''}
                          </li>
                        )
                      })}
                    </ul>
                  </div>
                )}

                {advisory.top_recommendation && (
                  <div className="rec">
                    <p>
                      Top recommendation:{' '}
                      <strong>{displayText(advisory.top_recommendation.player_name, 'Player')}</strong>{' '}
                      {displayText(advisory.top_recommendation.stat)}{' '}
                      {displayText(advisory.top_recommendation.projected_value)}
                      {advisory.top_recommendation.confidence_pct != null
                        ? ` (${advisory.top_recommendation.confidence_pct}% conf)`
                        : ''}
                    </p>
                    {advisory.top_recommendation.reason != null && (
                      <p className="muted">{displayText(advisory.top_recommendation.reason)}</p>
                    )}
                  </div>
                )}

                {!!advisory.recent_headlines?.length && (
                  <GameHeadlines items={advisory.recent_headlines} />
                )}
              </section>
            )}

            <section className="split" aria-label="Explainability">
              <h2>Top explainability features</h2>
              <div className="split-grid">
                <ExplainTable title={`Home · ${home.abbr}`} block={result.explainability?.home} />
                <ExplainTable title={`Away · ${away.abbr}`} block={result.explainability?.away} />
              </div>
            </section>

            <section className="players" aria-label="Player projections">
              <h2>Player projections</h2>
              <PlayerTable
                title={`Home · ${game.home_team_name || home.abbr}`}
                block={result.projected_player_performance?.home}
              />
              <PlayerTable
                title={`Away · ${game.away_team_name || away.abbr}`}
                block={result.projected_player_performance?.away}
              />
            </section>
          </>
        )}
      </div>
    </AppShell>
  )
}
