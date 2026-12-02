import type { PlayerProjection } from '../types'
import { sumTeamProjection } from './boxScore'

export type H2HGroup = 'shooting' | 'team'

export interface H2HStatRow {
  id: string
  label: string
  group: H2HGroup
  away: string
  home: string
}

function pickNum(row: PlayerProjection, keys: string[]): number | null {
  for (const key of keys) {
    const raw = row[key]
    if (raw == null || raw === '') continue
    if (typeof raw === 'string' && /^\d+\s*-\s*\d+$/.test(raw.trim())) {
      continue
    }
    const n = Number(raw)
    if (Number.isFinite(n)) return n
  }
  return null
}

function parsePair(row: PlayerProjection, pairKeys: string[], madeKeys: string[], attKeys: string[]): [number, number] | null {
  for (const key of pairKeys) {
    const raw = row[key]
    if (typeof raw === 'string' && /^\d+\s*-\s*\d+$/.test(raw.trim())) {
      const [m, a] = raw.trim().replace(/\s+/g, '').split('-').map(Number)
      if (Number.isFinite(m) && Number.isFinite(a) && a >= 0) return [m, a]
    }
  }
  const made = pickNum(row, madeKeys)
  const att = pickNum(row, attKeys)
  if (made == null || att == null) return null
  return [made, att]
}

function fmtInt(n: number | null): string | null {
  if (n == null || !Number.isFinite(n)) return null
  return String(Math.round(n))
}

function fmtPct(made: number, att: number): string {
  if (!att) return '0.0'
  return ((made / att) * 100).toFixed(1)
}

function fmtPair(made: number, att: number): string {
  return `${Math.round(made)}/${Math.round(att)}`
}

function fmtDec(n: number | null, places = 1): string | null {
  if (n == null || !Number.isFinite(n)) return null
  return n.toFixed(places)
}

/** Merge optional API team totals over summed player rows. */
export function teamStatBag(
  players: PlayerProjection[],
  label: string,
  totals?: Record<string, unknown> | null,
): PlayerProjection {
  const summed = sumTeamProjection(players, label)
  if (!totals) return summed
  return { ...summed, ...totals, player_name: label }
}

function both(
  away: string | null,
  home: string | null,
): { away: string; home: string } | null {
  if (away == null && home == null) return null
  return { away: away ?? '—', home: home ?? '—' }
}

/** Build StatMuse-style H2H rows; omit rows with no data on either side. */
export function buildH2HRows(
  away: PlayerProjection,
  home: PlayerProjection,
): H2HStatRow[] {
  const rows: H2HStatRow[] = []

  const awayFg = parsePair(
    away,
    ['fg', 'FG', 'field_goals'],
    ['fgm', 'fg_made', 'projected_fgm', 'field_goals_made'],
    ['fga', 'fg_attempted', 'projected_fga', 'field_goals_attempted'],
  )
  const homeFg = parsePair(
    home,
    ['fg', 'FG', 'field_goals'],
    ['fgm', 'fg_made', 'projected_fgm', 'field_goals_made'],
    ['fga', 'fg_attempted', 'projected_fga', 'field_goals_attempted'],
  )
  if (awayFg || homeFg) {
    const pair = both(
      awayFg ? fmtPair(awayFg[0], awayFg[1]) : null,
      homeFg ? fmtPair(homeFg[0], homeFg[1]) : null,
    )
    if (pair) rows.push({ id: 'fg', label: 'Field goals', group: 'shooting', ...pair })
    const pct = both(
      awayFg ? fmtPct(awayFg[0], awayFg[1]) : null,
      homeFg ? fmtPct(homeFg[0], homeFg[1]) : null,
    )
    if (pct) rows.push({ id: 'fg_pct', label: 'Field goal %', group: 'shooting', ...pct })
  }

  const away3 = parsePair(
    away,
    ['three', 'fg3', '3pt'],
    ['fg3m', 'three_made', 'projected_fg3m', 'three_pointers_made'],
    ['fg3a', 'three_attempted', 'projected_fg3a', 'three_pointers_attempted'],
  )
  const home3 = parsePair(
    home,
    ['three', 'fg3', '3pt'],
    ['fg3m', 'three_made', 'projected_fg3m', 'three_pointers_made'],
    ['fg3a', 'three_attempted', 'projected_fg3a', 'three_pointers_attempted'],
  )
  if (away3 || home3) {
    const pair = both(
      away3 ? fmtPair(away3[0], away3[1]) : null,
      home3 ? fmtPair(home3[0], home3[1]) : null,
    )
    if (pair) rows.push({ id: 'three', label: '3-pointers', group: 'shooting', ...pair })
    const pct = both(
      away3 ? fmtPct(away3[0], away3[1]) : null,
      home3 ? fmtPct(home3[0], home3[1]) : null,
    )
    if (pct) rows.push({ id: 'three_pct', label: '3-point %', group: 'shooting', ...pct })
  }

  const awayFt = parsePair(
    away,
    ['ft', 'FT'],
    ['ftm', 'ft_made', 'projected_ftm', 'free_throws_made'],
    ['fta', 'ft_attempted', 'projected_fta', 'free_throws_attempted'],
  )
  const homeFt = parsePair(
    home,
    ['ft', 'FT'],
    ['ftm', 'ft_made', 'projected_ftm', 'free_throws_made'],
    ['fta', 'ft_attempted', 'projected_fta', 'free_throws_attempted'],
  )
  if (awayFt || homeFt) {
    const pair = both(
      awayFt ? fmtPair(awayFt[0], awayFt[1]) : null,
      homeFt ? fmtPair(homeFt[0], homeFt[1]) : null,
    )
    if (pair) rows.push({ id: 'ft', label: 'Free throws', group: 'shooting', ...pair })
    const pct = both(
      awayFt ? fmtPct(awayFt[0], awayFt[1]) : null,
      homeFt ? fmtPct(homeFt[0], homeFt[1]) : null,
    )
    if (pct) rows.push({ id: 'ft_pct', label: 'Free throw %', group: 'shooting', ...pct })
  }

  const teamSpecs: Array<{
    id: string
    label: string
    keys: string[]
    decimals?: number
  }> = [
    { id: 'pts', label: 'Points', keys: ['projected_points', 'points', 'pts', 'PTS'] },
    { id: 'reb', label: 'Total rebounds', keys: ['projected_rebounds', 'rebounds', 'reb', 'REB'] },
    { id: 'oreb', label: 'Offensive rebounds', keys: ['oreb', 'offensive_rebounds'] },
    { id: 'dreb', label: 'Defensive rebounds', keys: ['dreb', 'defensive_rebounds'] },
    { id: 'ast', label: 'Assists', keys: ['projected_assists', 'assists', 'ast', 'AST'] },
    { id: 'blk', label: 'Blocks', keys: ['projected_blocks', 'blocks', 'blk', 'BLK'] },
    { id: 'stl', label: 'Steals', keys: ['projected_steals', 'steals', 'stl', 'STL'] },
    { id: 'to', label: 'Turnovers', keys: ['projected_turnovers', 'turnovers', 'tov', 'to', 'TO'] },
    {
      id: 'pot',
      label: 'Points off turnovers',
      keys: ['points_off_turnovers', 'pts_off_tov'],
    },
    { id: 'fbp', label: 'Fast break points', keys: ['fast_break_points', 'fastBreakPoints'] },
    { id: 'pip', label: 'Points in the paint', keys: ['points_in_paint', 'paint_points'] },
    {
      id: 'ppp',
      label: 'Points per possession',
      keys: ['points_per_possession', 'ppp'],
      decimals: 2,
    },
    { id: 'pf', label: 'Personal fouls', keys: ['projected_fouls', 'personal_fouls', 'fouls', 'pf', 'PF'] },
    { id: 'lead', label: 'Largest lead', keys: ['largest_lead', 'largestLead'] },
    { id: 'min', label: 'Minutes', keys: ['projected_minutes', 'minutes', 'min', 'MIN'], decimals: 1 },
  ]

  for (const spec of teamSpecs) {
    const a = pickNum(away, spec.keys)
    const h = pickNum(home, spec.keys)
    if (a == null && h == null) continue
    const pair = both(
      spec.decimals != null ? fmtDec(a, spec.decimals) : fmtInt(a),
      spec.decimals != null ? fmtDec(h, spec.decimals) : fmtInt(h),
    )
    if (pair) rows.push({ id: spec.id, label: spec.label, group: 'team', ...pair })
  }

  return rows
}
