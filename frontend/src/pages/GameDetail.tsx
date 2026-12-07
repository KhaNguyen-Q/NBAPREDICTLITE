import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import {
  DEFAULT_TIMEOUT_MS,
  defaultModel,
  fetchLiveBoxscore,
  fetchLiveGames,
  getApiBaseUrl,
  isAbortError,
  predictTeam,
} from '../api'
import AppShell from '../components/AppShell'
import LatestNewsWidget from '../components/LatestNewsWidget'
import { DetailFeedSkeleton } from '../components/PageSkeleton'
import PlayerPhoto from '../components/PlayerPhoto'
import Reveal from '../components/Reveal'
import Sheet from '../components/Sheet'
import { duplicateModelNote, modelOptionsFrom, resolveModelChoice, useModelCatalog } from '../hooks/useModelOptions'
import TeamLogo from '../components/TeamLogo'
import { confidenceBand, formatNumber, formatPct } from '../format'
import {
  boxScoreCell,
  formatPlayerName,
  playerPosition,
  resolveBoxScoreColumns,
} from '../lib/boxScore'
import { useDeferredSection } from '../hooks/useDeferredSection'
import { useDocumentMeta } from '../hooks/useDocumentMeta'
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
import HeadToHeadCompare from '../components/HeadToHeadCompare'

const LIVE_RESTRICT_MSG = 'Predictions are restricted to future scheduled games.'
/** How many times a "pending" projection response is re-requested automatically. */
const PROJECTION_AUTO_RETRIES = 2
const PROJECTION_RETRY_DELAY_MS = 4000

type ProjectionState = 'idle' | 'loading' | 'ready' | 'pending' | 'error'

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback
}

/** Keep projections/explainability/headlines from the previous model while a slim refetch lands. */
function retainHeavyPredictionFields(
  prev: TeamPredictionResponse | null,
  next: TeamPredictionResponse,
): TeamPredictionResponse {
  if (!prev) return next
  const headlines = next.advisory?.recent_headlines
  return {
    ...next,
    projected_player_performance:
      next.projected_player_performance ?? prev.projected_player_performance,
    explainability: next.explainability ?? prev.explainability,
    advisory: next.advisory
      ? {
          ...next.advisory,
          recent_headlines:
            headlines && headlines.length ? headlines : prev.advisory?.recent_headlines,
        }
      : prev.advisory,
  }
}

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
  const modelCatalog = useModelCatalog()
  const modelOptions = modelOptionsFrom(modelCatalog)
  // An old ?model=baseline link resolves to Champion when the champion is that same model.
  const model = resolveModelChoice((searchParams.get('model') as ModelChoice) || defaultModel(), modelCatalog)

  const [result, setResult] = useState<TeamPredictionResponse | null>(null)
  const [liveGame, setLiveGame] = useState<LiveGame | null>(null)
  const [liveBox, setLiveBox] = useState<LiveBoxscoreResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [detailFetched, setDetailFetched] = useState(false)
  // Bumped by the Retry button to rerun the whole load.
  const [loadAttempt, setLoadAttempt] = useState(0)
  // Set once the fast probability response is in; keys the second (full) request.
  const [baseLoadedFor, setBaseLoadedFor] = useState<string | null>(null)
  const [projectionState, setProjectionState] = useState<ProjectionState>('idle')
  const [projectionError, setProjectionError] = useState<string | null>(null)
  const [projectionAttempt, setProjectionAttempt] = useState(0)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [explainOpen, setExplainOpen] = useState(false)
  const [projTab, setProjTab] = useState<'away' | 'home' | 'h2h'>('away')
  const [liveTab, setLiveTab] = useState<'away' | 'home' | 'h2h'>('away')
  // True while a same-game refetch (model switch) is in flight; previous content stays visible.
  const [refreshing, setRefreshing] = useState(false)
  const displayedGameRef = useRef<string | null>(null)
  const refreshingRef = useRef(false)

  const markRefreshing = (next: boolean) => {
    refreshingRef.current = next
    setRefreshing(next)
  }

  const validIds = Number.isFinite(homeId) && Number.isFinite(awayId) && homeId > 0 && awayId > 0
  const closeAdvanced = useCallback(() => setAdvancedOpen(false), [])
  const closeExplain = useCallback(() => setExplainOpen(false), [])
  const showDetail = useDeferredSection(detailFetched)

  const requestKey = `${gameId}|${homeId}|${awayId}|${model}|${loadAttempt}`

  // Phase 1: live status, then a fast probability-only prediction so the page never waits on
  // player projections or headlines. Every request has a timeout, so this always settles.
  useEffect(() => {
    if (!validIds || !gameId) {
      displayedGameRef.current = null
      markRefreshing(false)
      setDetailFetched(true)
      setError('Missing game or team ids in the URL.')
      return
    }

    let cancelled = false
    const controller = new AbortController()
    const { signal } = controller
    const gameKey = `${gameId}|${homeId}|${awayId}`
    const keepContent = displayedGameRef.current === gameKey
    markRefreshing(keepContent)
    if (!keepContent) {
      setDetailFetched(false)
      setResult(null)
      setLiveBox(null)
      setProjectionState('idle')
    }
    setError(null)
    setBaseLoadedFor(null)
    setProjectionError(null)
    setProjectionAttempt(0)

    ;(async () => {
      let matched: LiveGame | null = null
      try {
        const livePayload = await fetchLiveGames(undefined, { signal })
        matched = matchLiveGame(livePayload.games || [], gameId, homeId, awayId)
        if (!cancelled) setLiveGame(matched)
      } catch {
        if (!cancelled) setLiveGame(null)
      }
      if (cancelled) return

      const status = String(matched?.status || '').toLowerCase()
      const isLiveOrFinal = status === 'live' || status === 'final'

      if (isLiveOrFinal && matched) {
        setError(LIVE_RESTRICT_MSG)
        setResult(null)
        const eventId = String(matched.espn_event_id || matched.game_id || gameId)
        try {
          const box = await withMinDuration(fetchLiveBoxscore(eventId, { signal }))
          if (!cancelled) setLiveBox(box)
        } catch (err) {
          if (!cancelled) {
            setLiveBox(null)
            console.warn(err)
          }
        }
        if (!cancelled) {
          displayedGameRef.current = gameKey
          markRefreshing(false)
          setDetailFetched(true)
        }
        return
      }

      try {
        const payload = await withMinDuration(
          predictTeam(
            {
              home_team_id: homeId,
              away_team_id: awayId,
              game_id: gameId,
              model,
              include_player_projection: false,
              include_headlines: false,
              log_prediction: false,
            },
            { signal, timeoutMs: DEFAULT_TIMEOUT_MS },
          ),
        )
        if (cancelled) return
        setResult((prev) => (keepContent ? retainHeavyPredictionFields(prev, payload) : payload))
        setError(null)
        setBaseLoadedFor(requestKey)
        displayedGameRef.current = gameKey
      } catch (err) {
        if (cancelled || isAbortError(err)) return
        if (!keepContent) setResult(null)
        setError(errorMessage(err, 'Prediction failed'))
        markRefreshing(false)
      } finally {
        if (!cancelled) setDetailFetched(true)
      }
    })()

    return () => {
      cancelled = true
      controller.abort()
    }
  }, [gameId, homeId, awayId, model, validIds, requestKey])

  // Phase 2: full payload (player projections + headlines). Failure here keeps the
  // probabilities on screen and only marks the projections section.
  useEffect(() => {
    if (!baseLoadedFor || baseLoadedFor !== requestKey) return
    let cancelled = false
    const controller = new AbortController()
    let retryTimer: number | undefined
    // Keep previously ready projections on screen during a same-game model switch.
    if (!refreshingRef.current) setProjectionState('loading')
    setProjectionError(null)

    predictTeam(
      {
        home_team_id: homeId,
        away_team_id: awayId,
        game_id: gameId,
        model,
        include_player_projection: true,
        include_headlines: true,
      },
      { signal: controller.signal },
    )
      .then((payload) => {
        if (cancelled) return
        setResult(payload)
        markRefreshing(false)
        if (payload.projection_status === 'pending') {
          setProjectionState('pending')
          if (projectionAttempt < PROJECTION_AUTO_RETRIES) {
            retryTimer = window.setTimeout(
              () => setProjectionAttempt((n) => n + 1),
              PROJECTION_RETRY_DELAY_MS,
            )
          }
        } else if (payload.projection_status === 'error') {
          setProjectionState('error')
          setProjectionError('Player projections are unavailable right now.')
        } else {
          setProjectionState('ready')
        }
      })
      .catch((err) => {
        if (cancelled || isAbortError(err)) return
        markRefreshing(false)
        setProjectionState('error')
        setProjectionError(errorMessage(err, 'Player projections failed to load.'))
      })

    return () => {
      cancelled = true
      controller.abort()
      if (retryTimer !== undefined) window.clearTimeout(retryTimer)
    }
  }, [baseLoadedFor, requestKey, projectionAttempt, gameId, homeId, awayId, model])

  const retryAll = useCallback(() => setLoadAttempt((n) => n + 1), [])
  const retryProjections = useCallback(() => setProjectionAttempt((n) => n + 1), [])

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
  const projectionDegraded =
    result?.projection_status === 'degraded' ||
    homeBlock?.projection_status === 'degraded' ||
    awayBlock?.projection_status === 'degraded'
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
            id="model-select"
            name="model"
            value={model}
            onChange={(e) => onModelChange(e.target.value as ModelChoice)}
            disabled={showingLiveBox}
          >
            {modelOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        {duplicateModelNote(modelCatalog) && <p className="rail-meta">{duplicateModelNote(modelCatalog)}</p>}
        {summary && (
          <p className="rail-meta">
            {summary.band} edge · {formatPct(summary.edge)} · {summary.favored}
          </p>
        )}
        <p className="rail-meta">
          Applies to this game. The slate's model picker only sets the starting choice.
        </p>
        {game?.feature_as_of_date ? (
          <p className="rail-meta">Team form as of {game.feature_as_of_date}</p>
        ) : null}
        {import.meta.env.DEV ? (
          <p className="rail-meta">
            Debug · ID {gameId} · API {getApiBaseUrl()}
          </p>
        ) : null}
      </div>
      <LatestNewsWidget />
    </>
  )

  const awayName = game?.away_team_name || liveGame?.away?.name || displayTeamName(away)
  const homeName = game?.home_team_name || liveGame?.home?.name || displayTeamName(home)
  useDocumentMeta({
    title: `${away.abbr} @ ${home.abbr} prediction`,
    description: `Win probability, player projections and explainability for ${awayName} at ${homeName}.`,
  })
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

        {!showDetail ? (
          <DetailFeedSkeleton />
        ) : (
          <>
        {refreshing ? (
          <p className="status" role="status" aria-live="polite">
            Updating prediction…
          </p>
        ) : null}
        <div className={refreshing ? 'detail-refreshing-body' : undefined} aria-busy={refreshing}>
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
          {liveGame?.status_detail ? <p className="lede">{liveGame.status_detail}</p> : null}
        </Reveal>

        {error && (
          <div className="status error status-with-action" role="alert">
            <p>{error}</p>
            {error !== LIVE_RESTRICT_MSG && validIds && gameId ? (
              <button type="button" className="ghost-btn" onClick={retryAll}>
                Retry
              </button>
            ) : null}
          </div>
        )}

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
              <HeadToHeadCompare
                awayAbbr={away.abbr}
                homeAbbr={home.abbr}
                awayTeamId={away.teamId}
                homeTeamId={home.teamId}
                awayName={awayName}
                homeName={homeName}
                awayPlayers={liveAwayPlayers}
                homePlayers={liveHomePlayers}
                awayTotals={liveBox?.away?.totals}
                homeTotals={liveBox?.home?.totals}
                awayScore={liveGame?.away_score}
                homeScore={liveGame?.home_score}
                statusLabel={
                  liveStatus === 'final'
                    ? 'Final'
                    : liveStatus === 'live'
                      ? liveGame?.status_detail || 'Live'
                      : 'Live'
                }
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
                    ? `${summary.band} edge on ${summary.favored} · ${formatPct(summary.edge)} gap`
                    : '—'}
                </p>
              </article>
            </Reveal>

            {report.home_win_ci_low != null && report.home_win_ci_high != null && (
              <p className="muted ci-line">
                Home win range ({Math.round((report.interval_level ?? 0.8) * 100)}%) {formatPct(report.home_win_ci_low)} –{' '}
                {formatPct(report.home_win_ci_high)}
                {report.model_spread_std
                  ? ` · models disagree by σ ${formatNumber(report.model_spread_std, 3)}`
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
                {projectionState !== 'loading' ? (
                  <TeamSwitcher
                  awayLabel={away.abbr}
                  homeLabel={home.abbr}
                  value={projTab}
                  onChange={setProjTab}
                />
                ) : null}
              </div>
              {projectionState === 'ready' && result?.roster_status === 'stale' ? (
                <p className="status" role="note">
                  {result.roster_as_of_utc
                    ? `Rosters were last checked ${result.roster_as_of_utc.slice(0, 10)}, so recent trades or signings may be missing.`
                    : 'Rosters come from an older snapshot, so recent trades or signings may be missing.'}
                </p>
              ) : null}
              {projectionState === 'loading' || projectionState === 'idle' ? (
                <p className="status" role="status" aria-live="polite">
                  Loading player projections…
                </p>
              ) : null}
              {projectionState === 'pending' || projectionState === 'error' ? (
                <div
                  className={`status status-with-action${projectionState === 'error' ? ' error' : ''}`}
                  role="status"
                  aria-live="polite"
                >
                  <p>
                    {projectionState === 'pending'
                      ? 'Player projections are still being computed.'
                      : projectionError || 'Player projections failed to load.'}
                  </p>
                  <button type="button" className="ghost-btn" onClick={retryProjections}>
                    Retry
                  </button>
                </div>
              ) : null}
              {projectionState === 'ready' && projTab === 'away' && (
                <ProjectionPanel
                  title={`Away · ${game.away_team_name || away.abbr}`}
                  block={awayBlock}
                />
              )}
              {projectionState === 'ready' && projTab === 'home' && (
                <ProjectionPanel
                  title={`Home · ${game.home_team_name || home.abbr}`}
                  block={homeBlock}
                />
              )}
              {projectionState === 'ready' && projTab === 'h2h' && projectionDegraded && (
                <p className="status" role="status" aria-live="polite">
                  Projected team totals failed our consistency checks, so the head-to-head comparison is
                  hidden. Player lines are still shown on the Away and Home tabs.
                </p>
              )}
              {projectionState === 'ready' && projTab === 'h2h' && !projectionDegraded && (
                <HeadToHeadCompare
                  awayAbbr={away.abbr}
                  homeAbbr={home.abbr}
                  awayTeamId={away.teamId}
                  homeTeamId={home.teamId}
                  awayName={game.away_team_name || awayName}
                  homeName={game.home_team_name || homeName}
                  awayPlayers={awayPlayers}
                  homePlayers={homePlayers}
                  awayTotals={awayBlock?.totals}
                  homeTotals={homeBlock?.totals}
                  statusLabel="Projected"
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
