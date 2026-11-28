import { useMemo, useState } from 'react'
import {
  FALLBACK_STANDINGS,
  formatPct,
  gamesBehind,
  rankedStandings,
  type StandingRow,
} from '../data/standings'
import { getTeamMeta } from '../teams'
import TeamLogo from './TeamLogo'

type ConfFilter = 'East' | 'West' | 'All'

export default function StandingsWidget({ rows }: { rows?: StandingRow[] }) {
  const [conf, setConf] = useState<ConfFilter>('East')
  const source = rows?.length ? rows : FALLBACK_STANDINGS
  const ranked = useMemo(() => rankedStandings(source, conf), [source, conf])
  const leader = ranked[0]
  const confLabel =
    conf === 'East' ? 'Eastern' : conf === 'West' ? 'Western' : 'NBA'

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
        <table className="standings-table">
          <thead>
            <tr>
              <th className="col-rank" />
              <th className="col-team">{confLabel}</th>
              <th>W</th>
              <th>L</th>
              <th>PCT</th>
              <th>GB</th>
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
                  <td>{row.wins}</td>
                  <td>{row.losses}</td>
                  <td>{formatPct(row.wins, row.losses)}</td>
                  <td>{idx === 0 ? '—' : gb.toFixed(1)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p className="rail-meta">Sample standings · swap when API lands</p>
    </section>
  )
}
