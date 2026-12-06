import { useEffect, useMemo, useState } from 'react'
import { fetchStandings } from '../api'
import {
  formatPct,
  gamesBehind,
  rankedStandings,
  type StandingRow,
} from '../data/standings'
import { getTeamMeta } from '../teams'
import TeamLogo from './TeamLogo'
import { Skeleton } from './ui/skeleton'

type ConfFilter = 'East' | 'West' | 'All'

function confToApi(conf: ConfFilter): 'east' | 'west' | 'all' {
  if (conf === 'East') return 'east'
  if (conf === 'West') return 'west'
  return 'all'
}

export default function StandingsWidget({ rows }: { rows?: StandingRow[] }) {
  const [conf, setConf] = useState<ConfFilter>('East')
  const [apiRows, setApiRows] = useState<StandingRow[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(!rows?.length)

  useEffect(() => {
    if (rows?.length) {
      setLoading(false)
      return
    }
    let cancelled = false
    setLoading(true)
    fetchStandings('all')
      .then((payload) => {
        if (cancelled) return
        const mapped: StandingRow[] = (payload.teams || []).map((t) => ({
          abbr: t.abbrev,
          wins: t.w,
          losses: t.l,
          conference: (t.conference === 'West' ? 'West' : 'East') as StandingRow['conference'],
        }))
        setApiRows(mapped)
        setError(null)
      })
      .catch((err: Error) => {
        if (cancelled) return
        setApiRows(null)
        setError(err.message || 'Standings unavailable')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [rows])

  const live = Boolean(rows?.length || (apiRows && apiRows.length > 0 && !error))
  const source = rows?.length ? rows : apiRows || []
  const ranked = useMemo(() => rankedStandings(source, conf), [source, conf])
  const leader = ranked[0]
  const confLabel = conf === 'East' ? 'Eastern' : conf === 'West' ? 'Western' : 'NBA'

  return (
    <section className="rail-card widget-card standings-widget" aria-label="NBA Standings">
      <div className="widget-head">
        <h2>NBA Standings</h2>
        <div className="seg-toggle" role="tablist" aria-label="Conference">
          {(['East', 'West', 'All'] as const).map((opt) => (
            <button
              key={opt}
              type="button"
              role="tab"
              aria-selected={conf === opt}
              className={conf === opt ? 'seg active' : 'seg'}
              onClick={() => setConf(opt)}
            >
              {opt}
            </button>
          ))}
        </div>
      </div>

      <div className="standings-table-wrap">
        {loading && (
          <div className="standings-skel" aria-hidden aria-busy="true">
            <div className="standings-skel-row">
              <Skeleton className="sk-line sk-w-6" />
              <Skeleton className="sk-line" />
              <Skeleton className="sk-line sk-w-8" />
              <Skeleton className="sk-line sk-w-8" />
              <Skeleton className="sk-line sk-w-10" />
              <Skeleton className="sk-line sk-w-8" />
            </div>
            {Array.from({ length: 8 }).map((_, i) => (
              <div className="standings-skel-row" key={`st-sk-${i}`}>
                <Skeleton className="sk-line sk-w-6" />
                <span className="standings-team">
                  <Skeleton className="sk-circle sk-5" />
                  <Skeleton className="sk-line" />
                </span>
                <Skeleton className="sk-line sk-w-8" />
                <Skeleton className="sk-line sk-w-8" />
                <Skeleton className="sk-line sk-w-10" />
                <Skeleton className="sk-line sk-w-8" />
              </div>
            ))}
          </div>
        )}
        {!loading && error && !live && (
          <p className="rail-meta status error">Standings unavailable</p>
        )}
        {!loading && live && (
          <table className="standings-table">
            <thead>
              <tr>
                <th className="col-rank" scope="col">
                  <span className="sr-only">Rank</span>
                </th>
                <th className="col-team" scope="col">{confLabel}</th>
                <th className="col-stat" scope="col">
                  <abbr title="Wins">W</abbr>
                </th>
                <th className="col-stat" scope="col">
                  <abbr title="Losses">L</abbr>
                </th>
                <th className="col-pct" scope="col">
                  <abbr title="Win percentage">PCT</abbr>
                </th>
                <th className="col-gb" scope="col">
                  <abbr title="Games behind">GB</abbr>
                </th>
              </tr>
            </thead>
            <tbody>
              {ranked.map((row, idx) => {
                const meta = getTeamMeta(row.abbr)
                const gb = leader ? gamesBehind(leader, row) : 0
                return (
                  <tr key={row.abbr}>
                    <td className="col-rank muted-cell">{idx + 1}</td>
                    <td className="col-team">
                      <span className="standings-team">
                        <TeamLogo abbr={meta.abbr} teamId={meta.teamId} size="sm" />
                        <span>{meta.name}</span>
                      </span>
                    </td>
                    <td className="col-stat">{row.wins}</td>
                    <td className="col-stat">{row.losses}</td>
                    <td className="col-pct">{formatPct(row.wins, row.losses)}</td>
                    <td className="col-gb">{idx === 0 ? '—' : gb.toFixed(1)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </div>
      {live && <p className="rail-meta">Live standings · {confToApi(conf)}</p>}
    </section>
  )
}
