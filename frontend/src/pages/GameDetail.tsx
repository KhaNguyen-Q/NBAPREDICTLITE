import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import {
  defaultModel,
  fetchLiveBoxscore,
  fetchLiveGames,
  getApiBaseUrl,
  predictTeam,
} from '../api'
import AppShell from '../components/AppShell'
import LatestNewsWidget from '../components/LatestNewsWidget'
import PageSkeleton from '../components/PageSkeleton'
import PlayerPhoto from '../components/PlayerPhoto'
import Reveal from '../components/Reveal'
import Sheet from '../components/Sheet'
import StandingsWidget from '../components/StandingsWidget'
import TeamLogo from '../components/TeamLogo'
import { confidenceBand, formatNumber, formatPct } from '../format'
import {
  boxScoreCell,
  formatPlayerName,
  playerPosition,
  resolveBoxScoreColumns,
  sumTeamProjection,
  type BoxScoreColId,
} from '../lib/boxScore'
import { humanizeImpact, humanizeKey } from '../lib/labels'
import { withMinDuration } from '../lib/minDuration'
import { displayTeamName, getTeamMeta } from '../teams'
import type {
  ExplainBlock,
  Headline,
  LiveBoxscoreResponse,
  LiveGame,
  ModelChoice,
  PlayerProjection,
  TeamPredictionResponse,
  TeamProjectionBlock,
  TopRecommendation,
} from '../types'

const LIVE_RESTRICT_MSG = 'Predictions are restricted to future scheduled games.'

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
        obj.absence_redistribution ? 'Absence redistribution on' : 'Absence redistribution off',
      )
    }
    const factors = obj.opponent_factors
    if (factors && typeof factors === 'object' && !Array.isArray(factors)) {
      const src = (factors as Record<string, unknown>).source
      parts.push(src ? `Opponent factors (${displayText(src)})` : 'Opponent factors')
    }
    if (parts.length) return parts.join(' · ')
  }
  return displayText(value)
}

function matchLiveGame(
  games: LiveGame[],
  gameId: string,
  homeId: number,
  awayId: number,
): LiveGame | null {
  const byId =
    games.find((g) => String(g.game_id) === String(gameId)) ||
    games.find((g) => String(g.prediction_game_id || '') === String(gameId)) ||
    games.find((g) => String(g.espn_event_id || '') === String(gameId))
  if (byId) return byId
  return (
    games.find(
      (g) =>
        Number(g.home_team_id) === homeId &&
        Number(g.away_team_id) === awayId &&
        String(g.status || '').toLowerCase() !== 'scheduled',
    ) || null
  )
}

function briefHighlights(narrative: string): string[] {
  const parts = narrative
    .split(/(?<=\.)\s+/)
    .map((s) => s.trim())
    .filter(Boolean)
  return parts.filter((p) => !/^Top stat angle:/i.test(p)).slice(0, 4)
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
        {humanizeKey(block.method || 'explain')} · from explanation{' '}
        {formatPct(block.probability_from_explanation, 2)}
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
                <td>{humanizeKey(row.feature)}</td>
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

function BoxScoreTable({
  title,
  players,
  metaLines,
  note,
}: {
  title?: string
  players: PlayerProjection[]
  metaLines?: string[]
  note?: string
}) {
  const columns = resolveBoxScoreColumns(players)
  return (
    <div className="panel wide boxscore-panel">
      {title ? (
        <div className="boxscore-head">
          <h3>{title}</h3>
        </div>
      ) : null}
      {metaLines?.map((line) => (
        <p key={line} className="muted boxscore-meta">
          {line}
        </p>
      ))}
      {note ? <p className="note">{note}</p> : null}
      {players.length === 0 ? (
        <p className="muted">No player rows for this side.</p>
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
                                {pos ? <span className="player-pos"> · {pos}</span> : null}
                                {badge ? <span className="player-injury">{badge}</span> : null}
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

function HeadToHeadTotals({
  awayLabel,
  homeLabel,
  awayPlayers,
  homePlayers,
}: {
  awayLabel: string
  homeLabel: string
  awayPlayers: PlayerProjection[]
  homePlayers: PlayerProjection[]
}) {
  const awayTot = useMemo(
    () => sumTeamProjection(awayPlayers, awayLabel),
    [awayPlayers, awayLabel],
  )
  const homeTot = useMemo(
    () => sumTeamProjection(homePlayers, homeLabel),
    [homePlayers, homeLabel],
  )
  const columns = resolveBoxScoreColumns([awayTot, homeTot]).filter((c) => c.id !== 'player')

  if (!columns.length) {
    return <p className="muted">Not enough stats to compare teams.</p>
  }

  return (
    <div className="panel wide boxscore-panel h2h-panel">
      <div className="table-scroll">
        <table className="boxscore-table h2h-table">
          <thead>
            <tr>
              <th className="player-col">Team</th>
              {columns.map((col) => (
                <th key={col.id} className="num">
                  {col.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[awayTot, homeTot].map((row) => (
              <tr key={String(row.player_name)}>
                <td className="player-col">
                  <span className="player-name">{String(row.player_name)}</span>
                </td>
                {columns.map((col) => (
                  <td key={col.id} className="num">
                    {boxScoreCell(row, col.id as BoxScoreColId)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function TeamSwitcher({
  awayLabel,
  homeLabel,
  value,
  onChange,
}: {
  awayLabel: string
  homeLabel: string
  value: 'away' | 'home' | 'h2h'
  onChange: (next: 'away' | 'home' | 'h2h') => void
}) {
  const opts: Array<{ id: 'away' | 'home' | 'h2h'; label: string }> = [
    { id: 'away', label: awayLabel },
    { id: 'home', label: homeLabel },
    { id: 'h2h', label: 'Head-to-head' },
  ]
  return (
    <div className="seg-toggle team-switcher" role="tablist" aria-label="Team view">
      {opts.map((opt) => (
        <button
          key={opt.id}
          type="button"
          role="tab"
          aria-selected={value === opt.id}
          className={value === opt.id ? 'seg active' : 'seg'}
          onClick={() => onChange(opt.id)}
        >
          {opt.label}
        </button>
      ))}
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
                <a className="game-headline-row" href={h.url} target="_blank" rel="noreferrer">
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

function TopPickCard({
  rec,
  roster,
}: {
  rec: TopRecommendation
  roster?: PlayerProjection[]
}) {
  const name = formatPlayerName(rec.player_name)
  const matched = roster?.find(
    (p) =>
      formatPlayerName(p.player_name).toLowerCase() === name.toLowerCase() ||
      (rec.player_id != null && p.player_id === rec.player_id),
  )
  const playerId =
    typeof rec.player_id === 'number'
      ? rec.player_id
      : typeof matched?.player_id === 'number'
        ? matched.player_id
        : undefined
  const photoUrl =
    typeof rec.photo_url === 'string'
      ? rec.photo_url
      : typeof matched?.photo_url === 'string'
        ? matched.photo_url
        : undefined
  const stat = displayText(rec.stat, 'PTS')
  const value = displayText(rec.projected_value, '—')
  return (
    <div className="top-pick">
      <p className="top-pick-label">Top recommendation</p>
      <div className="top-pick-row">
        <PlayerPhoto
          name={name === '—' ? 'Player' : name}
          playerId={playerId}
          photoUrl={photoUrl}
          size={56}
        />
        <div className="top-pick-copy">
          <p className="top-pick-name">{name}</p>
          <p className="top-pick-stat">
            {stat} <strong>{value}</strong>
            {rec.confidence_pct != null ? (
              <span className="top-pick-conf"> · {formatNumber(rec.confidence_pct, 0)}% conf</span>
            ) : null}
          </p>
        </div>
      </div>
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
  const [liveGame, setLiveGame] = useState<LiveGame | null>(null)
  const [liveBox, setLiveBox] = useState<LiveBoxscoreResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [explainOpen, setExplainOpen] = useState(false)
  const [projTab, setProjTab] = useState<'away' | 'home' | 'h2h'>('away')
  const [liveTab, setLiveTab] = useState<'away' | 'home' | 'h2h'>('away')

  const validIds = Number.isFinite(homeId) && Number.isFinite(awayId) && homeId > 0 && awayId > 0
  const closeAdvanced = useCallback(() => setAdvancedOpen(false), [])
  const closeExplain = useCallback(() => setExplainOpen(false), [])

  useEffect(() => {
    if (!validIds || !gameId) {
      setLoading(false)
      setError('Missing game or team ids in the URL.')
      return
    }

    let cancelled = false
    setLoading(true)
    setResult(null)
    setLiveBox(null)
    setError(null)

    ;(async () => {
      let matched: LiveGame | null = null
      try {
        const livePayload = await fetchLiveGames()
        matched = matchLiveGame(livePayload.games || [], gameId, homeId, awayId)
        if (!cancelled) setLiveGame(matched)
      } catch {
        if (!cancelled) setLiveGame(null)
      }

      const status = String(matched?.status || '').toLowerCase()
      const isLiveOrFinal = status === 'live' || status === 'final'

      if (isLiveOrFinal && matched) {
        if (!cancelled) {
          setError(LIVE_RESTRICT_MSG)
          setResult(null)
        }
        const eventId = String(matched.espn_event_id || matched.game_id || gameId)
        try {
          const box = await fetchLiveBoxscore(eventId)
          if (!cancelled) setLiveBox(box)
        } catch (err) {
          if (!cancelled) {
            setLiveBox(null)
            // Keep restriction message; append box fetch failure lightly via console only.
            console.warn(err)
          }
        }
        if (!cancelled) setLoading(false)
        return
      }

      try {
        const payload = await withMinDuration(
          predictTeam({
            home_team_id: homeId,
            away_team_id: awayId,
            game_id: gameId,
            model,
            include_player_projection: true,
            include_headlines: true,
          }),
        )
        if (!cancelled) {
          setResult(payload)
          setError(null)
        }
      } catch (err) {
        const message = err instanceof Error ? err.message : 'Prediction failed'
        if (!cancelled) {
          setResult(null)
          setError(message)
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()

    return () => {
      cancelled = true
    }
  }, [gameId, homeId, awayId, model, validIds])

  const report = result?.probability_report
  const game = result?.game
  const advisory = result?.advisory

  const away = getTeamMeta(
    awayId,
    game?.away_team_name || liveGame?.away_team_abbr || liveGame?.away?.name,
  )
  const home = getTeamMeta(
    homeId,
    game?.home_team_name || liveGame?.home_team_abbr || liveGame?.home?.name,
  )

  const summary = useMemo(() => {
    if (!report || !game) return null
    const homeProb = Number(report.home_win_probability)
    const awayProb = Number(report.away_win_probability)
    const favoredHome = homeProb >= awayProb
    const winProb = Math.max(homeProb, awayProb)
    return {
      favored: favoredHome
        ? game.home_team_name || displayTeamName(home)
        : game.away_team_name || displayTeamName(away),
      winProb,
      band: confidenceBand(winProb),
      edge: Math.abs(homeProb - awayProb),
    }
  }, [report, game, home, away])

  const highlights = useMemo(
    () => briefHighlights(displayText(advisory?.narrative)),
    [advisory?.narrative],
  )

  const homeBlock = result?.projected_player_performance?.home
  const awayBlock = result?.projected_player_performance?.away
  const homePlayers = homeBlock?.players || []
  const awayPlayers = awayBlock?.players || []

  const liveAwayPlayers = liveBox?.away?.players || []
  const liveHomePlayers = liveBox?.home?.players || []

  function onModelChange(next: ModelChoice) {
    const nextParams = new URLSearchParams(searchParams)
    nextParams.set('model', next)
    setSearchParams(nextParams)
  }

  const liveStatus = String(liveGame?.status || liveBox?.status || '').toLowerCase()
  const showingLiveBox = Boolean(liveBox && (liveStatus === 'live' || liveStatus === 'final'))

  const rightRail = (
    <>
      <div className="rail-card rail-card-compact">
        <h2>Model</h2>
        <label className="field">
          <span>Prediction model</span>
          <select
            value={model}
            onChange={(e) => onModelChange(e.target.value as ModelChoice)}
            disabled={showingLiveBox}
          >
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

  const awayName = game?.away_team_name || liveGame?.away?.name || displayTeamName(away)
  const homeName = game?.home_team_name || liveGame?.home?.name || displayTeamName(home)
  const headerDate =
    game?.game_date ||
    liveGame?.game_date ||
    liveGame?.status_detail ||
    (showingLiveBox ? 'Live game' : 'Scheduled game')

  return (
    <AppShell rightRail={rightRail}>
      <div className="feed detail-feed">
        <nav className="crumb">
          <Link to="/">← Slate</Link>
        </nav>

        <Reveal as="header" className="match-header">
          <p className="eyebrow">{headerDate}</p>
          <div className="match-teams">
            <div className="match-side">
              <TeamLogo abbr={away.abbr} teamId={away.teamId} name={awayName} size="lg" />
              <div>
                <p className="match-abbr">{away.abbr}</p>
                <h1>{awayName}</h1>
                {showingLiveBox && liveGame?.away_score != null ? (
                  <p className="match-live-score">{liveGame.away_score}</p>
                ) : null}
              </div>
            </div>
            <span className="at">@</span>
            <div className="match-side">
              <TeamLogo abbr={home.abbr} teamId={home.teamId} name={homeName} size="lg" />
              <div>
                <p className="match-abbr">{home.abbr}</p>
                <h1>{homeName}</h1>
                {showingLiveBox && liveGame?.home_score != null ? (
                  <p className="match-live-score">{liveGame.home_score}</p>
                ) : null}
              </div>
            </div>
          </div>
          <p className="lede">
            Game {gameId}
            {liveGame?.status_detail ? ` · ${liveGame.status_detail}` : ''}
          </p>
        </Reveal>

        {error && <p className="status error">{error}</p>}

        {showingLiveBox && (
          <Reveal as="section" className="players" aria-label="Live box score">
            <div className="section-head">
              <h2>{liveStatus === 'final' ? 'Final box score' : 'Live box score'}</h2>
              <TeamSwitcher
                awayLabel={away.abbr}
                homeLabel={home.abbr}
                value={liveTab}
                onChange={setLiveTab}
              />
            </div>
            {liveTab === 'away' && (
              <BoxScoreTable title={`Away · ${awayName}`} players={liveAwayPlayers} />
            )}
            {liveTab === 'home' && (
              <BoxScoreTable title={`Home · ${homeName}`} players={liveHomePlayers} />
            )}
            {liveTab === 'h2h' && (
              <HeadToHeadTotals
                awayLabel={away.abbr}
                homeLabel={home.abbr}
                awayPlayers={liveAwayPlayers}
                homePlayers={liveHomePlayers}
              />
            )}
          </Reveal>
        )}

        {!error && report && game && (
          <>
            <Reveal as="section" className="prob-grid" aria-label="Win probabilities">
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
            </Reveal>

            {report.home_win_ci_low != null && report.home_win_ci_high != null && (
              <p className="muted ci-line">
                Home win CI {formatPct(report.home_win_ci_low)} – {formatPct(report.home_win_ci_high)}
                {report.model_spread_std != null
                  ? ` (spread σ ${formatNumber(report.model_spread_std, 3)})`
                  : ''}
              </p>
            )}

            {advisory && (
              <Reveal as="section" className="brief" aria-label="Advisory brief">
                {advisory.top_recommendation && (
                  <TopPickCard
                    rec={advisory.top_recommendation}
                    roster={[...awayPlayers, ...homePlayers]}
                  />
                )}

                <div className="brief-main">
                  <h2>Game brief</h2>
                  {highlights.length ? (
                    <ul className="brief-points">
                      {highlights.map((line) => (
                        <li key={line}>{line}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="narrative">
                      {displayText(advisory.narrative, 'No narrative available.')}
                    </p>
                  )}

                  {!!advisory.confidence_drivers?.length && (
                    <div className="drivers-summary">
                      <h3>Confidence drivers</h3>
                      <div className="driver-chips">
                        {advisory.confidence_drivers.slice(0, 4).map((driver, idx) => {
                          const factor = humanizeKey(driver.factor, `Driver ${idx + 1}`)
                          const impact = humanizeImpact(driver.impact)
                          const tone = String(driver.impact || '').toLowerCase()
                          const chipClass =
                            tone === 'positive'
                              ? 'driver-chip pos'
                              : tone === 'negative'
                                ? 'driver-chip neg'
                                : 'driver-chip'
                          return (
                            <span key={`${factor}-${idx}`} className={chipClass}>
                              {factor}
                              {impact ? ` · ${impact}` : ''}
                            </span>
                          )
                        })}
                      </div>
                      <button
                        type="button"
                        className="ghost-btn"
                        onClick={() => setAdvancedOpen(true)}
                      >
                        Advanced
                      </button>
                    </div>
                  )}
                </div>

                {!!advisory.recent_headlines?.length && (
                  <GameHeadlines items={advisory.recent_headlines} />
                )}
              </Reveal>
            )}

            <Reveal as="section" className="players" aria-label="Player projections">
              <div className="section-head">
                <h2>Player projections</h2>
                <TeamSwitcher
                  awayLabel={away.abbr}
                  homeLabel={home.abbr}
                  value={projTab}
                  onChange={setProjTab}
                />
              </div>
              {projTab === 'away' && (
                <ProjectionPanel
                  title={`Away · ${game.away_team_name || away.abbr}`}
                  block={awayBlock}
                />
              )}
              {projTab === 'home' && (
                <ProjectionPanel
                  title={`Home · ${game.home_team_name || home.abbr}`}
                  block={homeBlock}
                />
              )}
              {projTab === 'h2h' && (
                <HeadToHeadTotals
                  awayLabel={away.abbr}
                  homeLabel={home.abbr}
                  awayPlayers={awayPlayers}
                  homePlayers={homePlayers}
                />
              )}
            </Reveal>

            <Reveal as="section" className="explain-footer" aria-label="Explainability">
              <button
                type="button"
                className="ghost-btn ghost-btn-block"
                onClick={() => setExplainOpen(true)}
              >
                Top explainability features
              </button>
            </Reveal>

            <Sheet open={advancedOpen} title="Advanced drivers" onClose={closeAdvanced}>
              {!advisory?.confidence_drivers?.length ? (
                <p className="muted">No advanced drivers.</p>
              ) : (
                <ul className="advanced-list">
                  {advisory.confidence_drivers.map((driver, idx) => {
                    const factor = humanizeKey(driver.factor, `Driver ${idx + 1}`)
                    const impact = humanizeImpact(driver.impact)
                    const detail = displayText(driver.detail)
                    return (
                      <li key={`${factor}-${idx}`}>
                        <p className="advanced-title">
                          {factor}
                          {impact ? <span className="muted"> · {impact}</span> : null}
                        </p>
                        {detail ? <p className="muted advanced-detail">{detail}</p> : null}
                      </li>
                    )
                  })}
                </ul>
              )}
              {advisory?.top_recommendation?.reason ? (
                <p className="muted advanced-detail" style={{ marginTop: '1rem' }}>
                  {displayText(advisory.top_recommendation.reason)}
                </p>
              ) : null}
            </Sheet>

            <Sheet open={explainOpen} title="Top explainability features" onClose={closeExplain}>
              <div className="split-grid">
                <ExplainTable title={`Home · ${home.abbr}`} block={result.explainability?.home} />
                <ExplainTable title={`Away · ${away.abbr}`} block={result.explainability?.away} />
              </div>
            </Sheet>
          </>
        )}
      </div>
    </AppShell>
  )
}

function ProjectionPanel({
  title,
  block,
}: {
  title: string
  block?: TeamProjectionBlock
}) {
  const players = block?.players || []
  const contextLine = formatContextAdjustment(block?.context_adjustment)
  const meta = [
    block?.projection_method != null ? displayText(block.projection_method) : '',
    contextLine ? `Context: ${contextLine}` : '',
  ].filter(Boolean)
  return (
    <BoxScoreTable
      title={title}
      players={players}
      metaLines={meta}
      note={block?.coverage_note != null ? displayText(block.coverage_note) : undefined}
    />
  )
}
