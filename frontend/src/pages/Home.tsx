import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { defaultModel, fetchLiveGames, fetchUpcomingGames } from '../api'
import AppShell from '../components/AppShell'
import LatestNewsWidget from '../components/LatestNewsWidget'
import {
  GameListSkeleton,
  ScoreStripSkeleton,
} from '../components/PageSkeleton'
import TeamLogo from '../components/TeamLogo'
import TickScore from '../components/TickScore'
import TopPredictionsWidget from '../components/TopPredictionsWidget'
import { useDeferredSection } from '../hooks/useDeferredSection'
import { useDocumentMeta } from '../hooks/useDocumentMeta'
import { duplicateModelNote, modelOptionsFrom, resolveModelChoice, useModelCatalog } from '../hooks/useModelOptions'
import { withMinDuration } from '../lib/minDuration'
import { displayTeamName, getTeamMeta } from '../teams'
import type { LiveGame, ModelChoice, UpcomingGame } from '../types'

type SubNav = 'schedule' | 'today'

const LIVE_POLL_MS = 2 * 60 * 1000

function gameLinkFromIds(
  gameId: string,
  homeTeamId: number,
  awayTeamId: number,
  model: ModelChoice,
) {
  return `/game/${encodeURIComponent(gameId)}?home=${homeTeamId}&away=${awayTeamId}&model=${model}`
}

function gameLink(game: UpcomingGame, model: ModelChoice) {
  return gameLinkFromIds(game.game_id, game.home_team_id, game.away_team_id, model)
}

function formatShortDate(iso: string) {
  const d = new Date(`${iso}T12:00:00`)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })
}

/** YYYY-MM-DD in the viewer's time zone. */
function localDayKey(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

/**
 * The viewer's calendar day for a game. ESPN schedule rows carry the UTC date of tip-off,
 * so a 7:30 PM ET game is dated tomorrow; prefer the tip-off timestamp (from the schedule or
 * the live scoreboard) converted to local time, and fall back to the stored date.
 */
function gameDay(game: UpcomingGame, live?: LiveGame | null): string {
  for (const iso of [game.start_time, live?.start_time]) {
    if (!iso) continue
    const d = new Date(iso)
    if (!Number.isNaN(d.getTime())) return localDayKey(d)
  }
  return game.game_date
}

function isToday(day: string) {
  return day === localDayKey(new Date())
}

/** Darken a team colour ~12% and pick the text colour with the higher contrast (WCAG 4.5:1). */
function scoreHalfStyle(hex: string): { background: string; color: string } {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim())
  if (!m) return { background: hex, color: '#fff' }
  const rgb = [0, 2, 4].map((i) => Math.round(parseInt(m[1].slice(i, i + 2), 16) * 0.88))
  const lum = (c: number) => {
    const v = c / 255
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
  }
  const l = 0.2126 * lum(rgb[0]) + 0.7152 * lum(rgb[1]) + 0.0722 * lum(rgb[2])
  const onWhite = 1.05 / (l + 0.05)
  const onInk = (l + 0.05) / (0.0068 + 0.05) // #0f1419
  return {
    background: `rgb(${rgb.join(', ')})`,
    color: onWhite >= onInk ? '#fff' : '#0f1419',
  }
}

function liveStatusLabel(game: LiveGame): string {
  const status = String(game.status || '').toLowerCase()
  if (status === 'live') {
    const period = game.period ? `Q${game.period}` : 'Live'
    const clock = game.clock && game.clock !== '0.0' ? ` ${game.clock}` : ''
    return `${period}${clock}`.trim()
  }
  if (status === 'final') return 'Final'
  return game.status_detail || (game.game_date ? formatShortDate(game.game_date) : 'Scheduled')
}

function ScoreMiniCard({
  game,
  model,
  live,
}: {
  game: UpcomingGame
  model: ModelChoice
  live?: LiveGame | null
}) {
  const away = getTeamMeta(live?.away_team_abbr || game.away_team_abbr || game.away_team_id)
  const home = getTeamMeta(live?.home_team_abbr || game.home_team_abbr || game.home_team_id)
  const status = String(live?.status || '').toLowerCase()
  const showScores = status === 'live' || status === 'final'
  const day = gameDay(game, live)
  const footLabel = live ? liveStatusLabel(live) : isToday(day) ? 'Today' : formatShortDate(day)

  return (
    <Link className="score-card" to={gameLink(game, model)}>
      <div className="score-half" style={scoreHalfStyle(away.primary)}>
        <span className="score-team">
          <TeamLogo abbr={away.abbr} teamId={away.teamId} size="sm" />
          <span>{away.abbr}</span>
        </span>
        {showScores ? (
          <TickScore value={live?.away_score} />
        ) : (
          <span className="score-num" aria-hidden>
            ·
          </span>
        )}
      </div>
      <div className="score-half" style={scoreHalfStyle(home.primary)}>
        <span className="score-team">
          <TeamLogo abbr={home.abbr} teamId={home.teamId} size="sm" />
          <span>{home.abbr}</span>
        </span>
        {showScores ? (
          <TickScore value={live?.home_score} />
        ) : (
          <span className="score-num" aria-hidden>
            ·
          </span>
        )}
      </div>
      <div className="score-foot">
        <span className={status === 'live' ? 'live-dot' : status === 'final' ? 'sched-dot' : isToday(day) ? 'live-dot' : 'sched-dot'}>
          {footLabel}
        </span>
        <span className="league">NBA</span>
      </div>
    </Link>
  )
}

function LiveScoreCard({ game, model }: { game: LiveGame; model: ModelChoice }) {
  const away = getTeamMeta(game.away_team_abbr || game.away_team_id)
  const home = getTeamMeta(game.home_team_abbr || game.home_team_id)
  const status = String(game.status || '').toLowerCase()
  const showScores = status === 'live' || status === 'final'
  const canLink =
    game.game_id &&
    Number(game.home_team_id) > 0 &&
    Number(game.away_team_id) > 0
  const to = canLink
    ? gameLinkFromIds(String(game.prediction_game_id || game.game_id), Number(game.home_team_id), Number(game.away_team_id), model)
    : '/'

  return (
    <Link className="score-card" to={to}>
      <div className="score-half" style={scoreHalfStyle(away.primary)}>
        <span className="score-team">
          <TeamLogo abbr={away.abbr} teamId={away.teamId} size="sm" />
          <span>{away.abbr}</span>
        </span>
        {showScores ? <TickScore value={game.away_score} /> : <span className="score-num" aria-hidden>·</span>}
      </div>
      <div className="score-half" style={scoreHalfStyle(home.primary)}>
        <span className="score-team">
          <TeamLogo abbr={home.abbr} teamId={home.teamId} size="sm" />
          <span>{home.abbr}</span>
        </span>
        {showScores ? <TickScore value={game.home_score} /> : <span className="score-num" aria-hidden>·</span>}
      </div>
      <div className="score-foot">
        <span className={status === 'live' ? 'live-dot' : 'sched-dot'}>{liveStatusLabel(game)}</span>
        <span className="league">NBA</span>
      </div>
    </Link>
  )
}

function GameRow({
  game,
  model,
  live,
}: {
  game: UpcomingGame
  model: ModelChoice
  live?: LiveGame | null
}) {
  const away = getTeamMeta(live?.away_team_abbr || game.away_team_abbr || game.away_team_id)
  const home = getTeamMeta(live?.home_team_abbr || game.home_team_abbr || game.home_team_id)
  const status = String(live?.status || '').toLowerCase()
  const day = gameDay(game, live)
  const today = isToday(day)
  const showScores = status === 'live' || status === 'final'

  return (
    <li>
      <Link className="live-row" to={gameLink(game, model)}>
        <div className="live-teams">
          <div className="live-team">
            <TeamLogo abbr={away.abbr} teamId={away.teamId} size="sm" />
            <span title={displayTeamName(away)}>{displayTeamName(away)}</span>
            {showScores && <TickScore value={live?.away_score} className="live-score-num" />}
          </div>
          <div className="live-team">
            <TeamLogo abbr={home.abbr} teamId={home.teamId} size="sm" />
            <span title={displayTeamName(home)}>{displayTeamName(home)}</span>
            {showScores && <TickScore value={live?.home_score} className="live-score-num" />}
          </div>
        </div>
        <div className="live-meta">
          <span className={status === 'live' ? 'live-clock' : today ? 'live-clock' : 'sched-clock'}>
            {live ? liveStatusLabel(live) : today ? 'Today' : formatShortDate(day)}
          </span>
          <span className="live-scores">
            <span className="predict-cta">Predict</span>
          </span>
        </div>
      </Link>
    </li>
  )
}

function indexLiveGames(games: LiveGame[]): Map<string, LiveGame> {
  const map = new Map<string, LiveGame>()
  for (const g of games) {
    if (g.prediction_game_id) map.set(String(g.prediction_game_id), g)
    if (g.game_id) map.set(String(g.game_id), g)
    if (g.espn_event_id) map.set(String(g.espn_event_id), g)
    const home = g.home_team_id
    const away = g.away_team_id
    const date = g.game_date
    if (home && away && date) {
      map.set(`${away}-${home}-${date}`, g)
    }
  }
  return map
}

function findLive(game: UpcomingGame, liveMap: Map<string, LiveGame>): LiveGame | null {
  return (
    liveMap.get(String(game.game_id)) ||
    liveMap.get(`${game.away_team_id}-${game.home_team_id}-${game.game_date}`) ||
    null
  )
}

export default function Home() {
  useDocumentMeta({ title: 'NBA predictions', path: '/' })
  const [games, setGames] = useState<UpcomingGame[]>([])
  const [liveGames, setLiveGames] = useState<LiveGame[]>([])
  const [error, setError] = useState<string | null>(null)
  const [gamesFetched, setGamesFetched] = useState(false)
  const [liveFetched, setLiveFetched] = useState(false)
  const [chosenModel, setModel] = useState<ModelChoice>(defaultModel())
  const modelCatalog = useModelCatalog()
  const modelOptions = modelOptionsFrom(modelCatalog)
  const model = resolveModelChoice(chosenModel, modelCatalog)
  // View and search live in the URL so a filtered slate can be shared and survives refresh.
  const [searchParams, setSearchParams] = useSearchParams()
  const subNav: SubNav = searchParams.get('view') === 'today' ? 'today' : 'schedule'
  const query = searchParams.get('q') ?? ''
  const updateParam = useCallback(
    (key: string, value: string | null) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          if (value) next.set(key, value)
          else next.delete(key)
          return next
        },
        { replace: true },
      )
    },
    [setSearchParams],
  )
  const setSubNav = (next: SubNav) => updateParam('view', next === 'today' ? 'today' : null)
  const setQuery = (next: string) => updateParam('q', next || null)
  const [loadAttempt, setLoadAttempt] = useState(0)

  const showGames = useDeferredSection(gamesFetched)
  const showStrip = useDeferredSection(gamesFetched || liveFetched)

  useEffect(() => {
    let cancelled = false
    setGamesFetched(false)
    setError(null)
    withMinDuration(fetchUpcomingGames(100))
      .then((payload) => {
        if (!cancelled) {
          setGames(payload.games || [])
          setError(null)
        }
      })
      .catch((err: Error) => {
        if (!cancelled) {
          setGames([])
          setError(err.message || 'Failed to load upcoming games')
        }
      })
      .finally(() => {
        if (!cancelled) setGamesFetched(true)
      })
    return () => {
      cancelled = true
    }
  }, [loadAttempt])

  useEffect(() => {
    let cancelled = false
    let timer: number | undefined

    const loadLive = () => {
      if (document.visibilityState === 'hidden') return
      withMinDuration(fetchLiveGames())
        .then((payload) => {
          if (!cancelled) {
            setLiveGames(payload.games || [])
            setLiveFetched(true)
          }
        })
        .catch(() => {
          if (!cancelled) {
            setLiveGames([])
            setLiveFetched(true)
          }
        })
    }

    loadLive()
    timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return
      fetchLiveGames()
        .then((payload) => {
          if (!cancelled) setLiveGames(payload.games || [])
        })
        .catch(() => {
          /* keep last good live snapshot */
        })
    }, LIVE_POLL_MS)

    const onVis = () => {
      if (document.visibilityState === 'visible') {
        fetchLiveGames()
          .then((payload) => {
            if (!cancelled) setLiveGames(payload.games || [])
          })
          .catch(() => undefined)
      }
    }
    document.addEventListener('visibilitychange', onVis)

    return () => {
      cancelled = true
      if (timer) window.clearInterval(timer)
      document.removeEventListener('visibilitychange', onVis)
    }
  }, [])

  const liveMap = useMemo(() => indexLiveGames(liveGames), [liveGames])

  const filtered = useMemo(() => {
    let list = games
    if (subNav === 'today') {
      list = list.filter((g) => isToday(gameDay(g, findLive(g, liveMap))))
    }
    const q = query.trim().toLowerCase()
    if (q) {
      list = list.filter((g) => {
        const away = getTeamMeta(g.away_team_abbr || g.away_team_id)
        const home = getTeamMeta(g.home_team_abbr || g.home_team_id)
        const hay = `${away.abbr} ${home.abbr} ${displayTeamName(away)} ${displayTeamName(home)} ${g.game_id} ${g.game_date}`.toLowerCase()
        return hay.includes(q)
      })
    }
    return list
  }, [games, subNav, query, liveMap])

  const todayCount = useMemo(
    () => games.filter((g) => isToday(gameDay(g, findLive(g, liveMap)))).length,
    [games, liveMap],
  )
  const stripGames = useMemo(() => filtered.slice(0, 12), [filtered])
  const liveOnly = useMemo(
    () => liveGames.filter((g) => String(g.status).toLowerCase() === 'live'),
    [liveGames],
  )

  const rightRail = (
    <>
      <div className="rail-card rail-card-compact">
        <div className="widget-head">
          <h2>Model</h2>
          <span className="rail-chip">{todayCount} today · {games.length} up</span>
        </div>
        <label className="field">
          <span>Default for predictions</span>
          <select
            id="slate-model-select"
            name="model"
            value={model}
            onChange={(e) => setModel(e.target.value as ModelChoice)}
          >
            {modelOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        {duplicateModelNote(modelCatalog) && <p className="rail-meta">{duplicateModelNote(modelCatalog)}</p>}
      </div>
      <TopPredictionsWidget games={games} model={model} />
      <LatestNewsWidget />
    </>
  )

  return (
    <AppShell rightRail={rightRail}>
      <div className="feed">
        <div className="search-wrap">
          <label className="sr-only" htmlFor="slate-search">
            Search games
          </label>
          <input
            id="slate-search"
            className="search-input"
            type="text"
            inputMode="search"
            role="searchbox"
            placeholder="Search teams or game id"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            autoComplete="off"
          />
        </div>

        <header className="hub-header">
          <h1>NBA</h1>
          <div className="pill-nav" role="tablist" aria-label="NBA views">
            <button
              type="button"
              role="tab"
              aria-selected={subNav === 'schedule'}
              className={subNav === 'schedule' ? 'pill active' : 'pill'}
              onClick={() => setSubNav('schedule')}
            >
              Schedule
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={subNav === 'today'}
              className={subNav === 'today' ? 'pill active' : 'pill'}
              onClick={() => setSubNav('today')}
            >
              Today{todayCount ? ` (${todayCount})` : ''}
            </button>
          </div>
        </header>

        {!showStrip ? (
          <ScoreStripSkeleton />
        ) : (
          <section
            id="score-strip"
            className="score-strip-wrap reveal reveal-in"
            aria-label="Score strip"
            tabIndex={-1}
          >
            <div className="score-strip">
              {liveOnly.length > 0
                ? liveOnly.map((game) => (
                    <LiveScoreCard
                      key={`live-${game.espn_event_id || game.game_id}`}
                      game={game}
                      model={model}
                    />
                  ))
                : stripGames.map((game) => (
                    <ScoreMiniCard
                      key={`strip-${game.game_id}`}
                      game={game}
                      model={model}
                      live={findLive(game, liveMap)}
                    />
                  ))}
              {liveOnly.length === 0 && stripGames.length === 0 && (
                <p className="status">No mini-cards to show.</p>
              )}
            </div>
          </section>
        )}

        {!showGames ? (
          <GameListSkeleton />
        ) : (
          <section className="live-panel reveal reveal-in" aria-label="Upcoming games">
            <div className="live-panel-head">
              <h2>{subNav === 'today' ? 'Today' : 'Upcoming'}</h2>
            </div>

            {error && (
              <div className="status error status-with-action" role="alert">
                <p>
                  Could not load the schedule. The prediction server may be waking up, which can
                  take up to a minute. ({error})
                </p>
                <button type="button" className="ghost-btn" onClick={() => setLoadAttempt((n) => n + 1)}>
                  Retry
                </button>
              </div>
            )}
            {!error && filtered.length === 0 && (
              <div className="status status-with-action">
                <p>
                  {query
                    ? `No games match “${query}”.`
                    : subNav === 'today'
                      ? 'No games tip off today.'
                      : 'No games match this view.'}
                </p>
                {query ? (
                  <button type="button" className="ghost-btn" onClick={() => setQuery('')}>
                    Clear search
                  </button>
                ) : null}
              </div>
            )}

            <ul className="live-list">
              {filtered.map((game) => (
                <GameRow
                  key={game.game_id}
                  game={game}
                  model={model}
                  live={findLive(game, liveMap)}
                />
              ))}
            </ul>
          </section>
        )}
      </div>
    </AppShell>
  )
}
