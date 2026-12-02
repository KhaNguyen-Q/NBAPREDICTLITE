import type { PlayerProjection } from '../types'

/** ESPN-style box-score column ids (display order). */
export type BoxScoreColId =
  | 'player'
  | 'min'
  | 'pts'
  | 'fg'
  | 'three'
  | 'ft'
  | 'reb'
  | 'ast'
  | 'stl'
  | 'blk'
  | 'to'
  | 'pf'
  | 'plusMinus'

export interface BoxScoreColumn {
  id: BoxScoreColId
  label: string
  align: 'left' | 'right'
}

const STAT_SPECS: Array<{
  id: Exclude<BoxScoreColId, 'player'>
  label: string
  /** Candidate keys on a player projection (first hit wins). */
  keys: string[]
  /** Pair keys for made-attempted (FG / 3PT / FT). */
  madeAttempted?: [string[], string[]]
}> = [
  { id: 'min', label: 'MIN', keys: ['projected_minutes', 'minutes', 'min', 'MIN'] },
  { id: 'pts', label: 'PTS', keys: ['projected_points', 'points', 'pts', 'PTS'] },
  {
    id: 'fg',
    label: 'FG',
    keys: ['fg', 'FG', 'projected_fg', 'field_goals'],
    madeAttempted: [
      ['fgm', 'fg_made', 'projected_fgm', 'field_goals_made'],
      ['fga', 'fg_attempted', 'projected_fga', 'field_goals_attempted'],
    ],
  },
  {
    id: 'three',
    label: '3PT',
    keys: ['three', 'fg3', '3pt', 'projected_fg3'],
    madeAttempted: [
      ['fg3m', 'three_made', 'projected_fg3m', 'three_pointers_made'],
      ['fg3a', 'three_attempted', 'projected_fg3a', 'three_pointers_attempted'],
    ],
  },
  {
    id: 'ft',
    label: 'FT',
    keys: ['ft', 'FT', 'projected_ft'],
    madeAttempted: [
      ['ftm', 'ft_made', 'projected_ftm', 'free_throws_made'],
      ['fta', 'ft_attempted', 'projected_fta', 'free_throws_attempted'],
    ],
  },
  {
    id: 'reb',
    label: 'REB',
    keys: ['projected_rebounds', 'rebounds', 'reb', 'REB'],
  },
  {
    id: 'ast',
    label: 'AST',
    keys: ['projected_assists', 'assists', 'ast', 'AST'],
  },
  {
    id: 'stl',
    label: 'STL',
    keys: ['projected_steals', 'steals', 'stl', 'STL'],
  },
  {
    id: 'blk',
    label: 'BLK',
    keys: ['projected_blocks', 'blocks', 'blk', 'BLK'],
  },
  {
    id: 'to',
    label: 'TO',
    keys: ['projected_turnovers', 'turnovers', 'tov', 'to', 'TO'],
  },
  {
    id: 'pf',
    label: 'PF',
    keys: ['projected_fouls', 'personal_fouls', 'fouls', 'pf', 'PF'],
  },
  {
    id: 'plusMinus',
    label: '+/-',
    keys: ['projected_plus_minus', 'plus_minus', 'plusMinus', 'pm'],
  },
]

function pick(player: PlayerProjection, keys: string[]): unknown {
  for (const key of keys) {
    if (key in player && player[key] != null && player[key] !== '') {
      return player[key]
    }
  }
  return undefined
}

function isPresent(value: unknown): boolean {
  if (value == null || value === '') return false
  if (typeof value === 'number' && Number.isNaN(value)) return false
  return true
}

/** "Last, First" → "First Last"; otherwise trim. */
export function formatPlayerName(raw: unknown): string {
  const name = typeof raw === 'string' ? raw.trim() : ''
  if (!name) return '—'
  const comma = name.indexOf(',')
  if (comma > 0) {
    const last = name.slice(0, comma).trim()
    const first = name.slice(comma + 1).trim()
    if (first && last) return `${first} ${last}`
  }
  return name
}

export function playerPosition(player: PlayerProjection): string | undefined {
  const raw = pick(player, ['position', 'pos', 'player_position', 'primary_position'])
  if (typeof raw !== 'string') return undefined
  const trimmed = raw.trim()
  return trimmed || undefined
}

export function formatStatValue(value: unknown, decimals = 0): string {
  if (value == null || value === '') return '—'
  if (typeof value === 'string') {
    const n = Number(value)
    if (!Number.isFinite(n)) return value
    return decimals > 0 ? n.toFixed(decimals) : String(Math.round(n))
  }
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return '—'
    return decimals > 0 ? value.toFixed(decimals) : String(Math.round(value))
  }
  return '—'
}

function formatMadeAttempted(made: unknown, attempted: unknown): string | null {
  if (!isPresent(made) || !isPresent(attempted)) return null
  const m = Math.round(Number(made))
  const a = Math.round(Number(attempted))
  if (!Number.isFinite(m) || !Number.isFinite(a)) return null
  return `${m}-${a}`
}

function cellForSpec(
  player: PlayerProjection,
  spec: (typeof STAT_SPECS)[number],
): string | null {
  if (spec.madeAttempted) {
    const made = pick(player, spec.madeAttempted[0])
    const attempted = pick(player, spec.madeAttempted[1])
    const pair = formatMadeAttempted(made, attempted)
    if (pair) return pair
  }
  const raw = pick(player, spec.keys)
  if (!isPresent(raw)) return null
  if (typeof raw === 'string' && raw.includes('-') && /^\d+\s*-\s*\d+$/.test(raw.trim())) {
    return raw.trim().replace(/\s+/g, '')
  }
  // Whole-number box-score feel for counting stats; keep one decimal only if clearly fractional minutes
  if (spec.id === 'min') {
    const n = Number(raw)
    if (Number.isFinite(n) && Math.abs(n - Math.round(n)) > 0.05) {
      return n.toFixed(1)
    }
  }
  if (spec.id === 'plusMinus') {
    const n = Number(raw)
    if (!Number.isFinite(n)) return null
    const rounded = Math.round(n)
    return rounded > 0 ? `+${rounded}` : String(rounded)
  }
  return formatStatValue(raw, 0)
}

/** Columns present for at least one player (Player always first). */
export function resolveBoxScoreColumns(players: PlayerProjection[]): BoxScoreColumn[] {
  const cols: BoxScoreColumn[] = [{ id: 'player', label: 'Player', align: 'left' }]
  for (const spec of STAT_SPECS) {
    const any = players.some((p) => cellForSpec(p, spec) != null)
    if (any) {
      cols.push({ id: spec.id, label: spec.label, align: 'right' })
    }
  }
  return cols
}

export function boxScoreCell(
  player: PlayerProjection,
  colId: BoxScoreColId,
): string {
  if (colId === 'player') return formatPlayerName(player.player_name)
  const spec = STAT_SPECS.find((s) => s.id === colId)
  if (!spec) return '—'
  return cellForSpec(player, spec) ?? '—'
}

function sumPair(values: Array<string | null>): string | null {
  let made = 0
  let att = 0
  let hits = 0
  for (const v of values) {
    if (!v || !/^\d+-\d+$/.test(v)) continue
    const [m, a] = v.split('-').map(Number)
    if (!Number.isFinite(m) || !Number.isFinite(a)) continue
    made += m
    att += a
    hits += 1
  }
  return hits ? `${made}-${att}` : null
}

/** Aggregate player rows into a single team-total projection row. */
export function sumTeamProjection(
  players: PlayerProjection[],
  teamLabel: string,
): PlayerProjection {
  const totals: PlayerProjection = { player_name: teamLabel }
  for (const spec of STAT_SPECS) {
    if (spec.madeAttempted) {
      const cells = players.map((p) => cellForSpec(p, spec))
      const pair = sumPair(cells)
      if (pair) {
        const [m, a] = pair.split('-').map(Number)
        totals[spec.madeAttempted[0][0]] = m
        totals[spec.madeAttempted[1][0]] = a
        totals[spec.keys[0]] = pair
      }
      continue
    }
    let sum = 0
    let hits = 0
    for (const p of players) {
      const raw = pick(p, spec.keys)
      const n = Number(raw)
      if (!Number.isFinite(n)) continue
      sum += n
      hits += 1
    }
    if (hits) {
      totals[spec.keys[0]] = Math.round(sum * 10) / 10
    }
  }
  return totals
}
