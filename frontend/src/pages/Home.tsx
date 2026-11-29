import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { defaultModel, fetchUpcomingGames, getApiBaseUrl } from '../api'
import AppShell from '../components/AppShell'
import LatestNewsWidget from '../components/LatestNewsWidget'
import PageSkeleton from '../components/PageSkeleton'
import StandingsWidget from '../components/StandingsWidget'
import TeamLogo from '../components/TeamLogo'
import TopPredictionsWidget from '../components/TopPredictionsWidget'
import { withMinDuration } from '../lib/minDuration'
import { displayTeamName, getTeamMeta } from '../teams'
import type { ModelChoice, UpcomingGame } from '../types'

type SubNav = 'schedule' | 'today'

function gameLink(game: UpcomingGame, model: ModelChoice) {
  return `/game/${encodeURIComponent(game.game_id)}?home=${game.home_team_id}&away=${game.away_team_id}&model=${model}`
}

function formatShortDate(iso: string) {
  const d = new Date(`${iso}T12:00:00`)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })
}

function isToday(iso: string) {
  const d = new Date(`${iso}T12:00:00`)
  if (Number.isNaN(d.getTime())) return false
  const now = new Date()
  return (
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate()
  )
}

function ScoreMiniCard({ game, model }: { game: UpcomingGame; model: ModelChoice }) {
  const away = getTeamMeta(game.away_team_abbr || game.away_team_id)
  const home = getTeamMeta(game.home_team_abbr || game.home_team_id)
  const liveToday = isToday(game.game_date)

  return (
    <Link className="score-card" to={gameLink(game, model)}>
      <div className="score-half" style={{ background: away.primary }}>
        <span className="score-team">
          <TeamLogo abbr={away.abbr} teamId={away.teamId} size="sm" />
          <span>{away.abbr}</span>
        </span>
        <span className="score-num" aria-hidden>
          ·
        </span>
      </div>
      <div className="score-half" style={{ background: home.primary }}>
        <span className="score-team">
          <TeamLogo abbr={home.abbr} teamId={home.teamId} size="sm" />
          <span>{home.abbr}</span>
        </span>
        <span className="score-num" aria-hidden>
          ·
        </span>
      </div>
      <div className="score-foot">
        <span className={liveToday ? 'live-dot' : 'sched-dot'}>
          {liveToday ? 'Today' : formatShortDate(game.game_date)}
        </span>
        <span className="league">NBA</span>
      </div>
    </Link>
  )
}

function GameRow({ game, model }: { game: UpcomingGame; model: ModelChoice }) {
  const away = getTeamMeta(game.away_team_abbr || game.away_team_id)
  const home = getTeamMeta(game.home_team_abbr || game.home_team_id)
  const today = isToday(game.game_date)

  return (
    <li>
      <Link className="live-row" to={gameLink(game, model)}>
        <div className="live-teams">
          <div className="live-team">
            <TeamLogo abbr={away.abbr} teamId={away.teamId} size="sm" />
            <span>{displayTeamName(away)}</span>
          </div>
          <div className="live-team">
            <TeamLogo abbr={home.abbr} teamId={home.teamId} size="sm" />
            <span>{displayTeamName(home)}</span>
          </div>
        </div>
        <div className="live-meta">
          <span className={today ? 'live-clock' : 'sched-clock'}>
            {today ? 'Today' : formatShortDate(game.game_date)}
          </span>
          <span className="live-scores">
            <span className="predict-cta">Predict</span>
          </span>
        </div>
      </Link>
    </li>
  )
}

export default function Home() {
  const [games, setGames] = useState<UpcomingGame[]>([])
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [model, setModel] = useState<ModelChoice>(defaultModel())
  const [subNav, setSubNav] = useState<SubNav>('schedule')
  const [query, setQuery] = useState('')

  useEffect(() => {
    let cancelled = false
    setLoading(true)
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
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const filtered = useMemo(() => {
    let list = games
    if (subNav === 'today') {
      list = list.filter((g) => isToday(g.game_date))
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
  }, [games, subNav, query])

  const todayCount = useMemo(() => games.filter((g) => isToday(g.game_date)).length, [games])
  /** Strip always mirrors the active pill so Today doesn't unmount hub chrome. */
  const stripGames = useMemo(() => filtered.slice(0, 12), [filtered])

  function goTodaySlate() {
    setSubNav('today')
    window.requestAnimationFrame(() => {
      document.getElementById('score-strip')?.focus({ preventScroll: true })
    })
  }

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
            value={model}
            onChange={(e) => setModel(e.target.value as ModelChoice)}
          >
            <option value="champion">Champion</option>
            <option value="tree">Tree</option>
            <option value="baseline">Baseline</option>
          </select>
        </label>
        <p className="rail-meta">API {getApiBaseUrl()}</p>
      </div>
      <StandingsWidget />
      <TopPredictionsWidget games={games} model={model} />
      <LatestNewsWidget />
    </>
  )

  if (loading) {
    return <PageSkeleton variant="home" />
  }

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
            type="search"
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
              className={subNav === 'schedule' ? 'pill active' : 'pill'}
              onClick={() => setSubNav('schedule')}
            >
              Schedule
            </button>
            <button
              type="button"
              className={subNav === 'today' ? 'pill active' : 'pill'}
              onClick={() => setSubNav('today')}
            >
              Today{todayCount ? ` (${todayCount})` : ''}
            </button>
          </div>
        </header>

        <button
          type="button"
          className="hub-banner"
          onClick={goTodaySlate}
          aria-pressed={subNav === 'today'}
        >
          <span>NBA Hub</span>
          <span className="hub-banner-cta">
            Today&apos;s slate
            <span aria-hidden> →</span>
          </span>
        </button>

        <section
          id="score-strip"
          className="score-strip-wrap"
          aria-label="Score strip"
          tabIndex={-1}
        >
          <div className="score-strip">
            {stripGames.map((game) => (
              <ScoreMiniCard key={`strip-${game.game_id}`} game={game} model={model} />
            ))}
            {stripGames.length === 0 && (
              <p className="status">No mini-cards to show.</p>
            )}
          </div>
        </section>

        <section className="live-panel" aria-label="Upcoming games">
          <div className="live-panel-head">
            <h2>{subNav === 'today' ? 'Today' : 'Upcoming'}</h2>
          </div>

          {error && (
            <p className="status error">
              Could not reach the API ({error}). Start FastAPI on port 8000 and confirm CORS_ORIGINS.
            </p>
          )}
          {!error && filtered.length === 0 && (
            <p className="status">No games match this view.</p>
          )}

          <ul className="live-list">
            {filtered.map((game) => (
              <GameRow key={game.game_id} game={game} model={model} />
            ))}
          </ul>
        </section>
      </div>
    </AppShell>
  )
}
