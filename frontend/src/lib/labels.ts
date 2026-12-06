/** Turn snake_case / feature keys into human labels. */

const KNOWN: Record<string, string> = {
  model_edge_strength: 'Model edge',
  data_drift: 'Data drift',
  availability_freshness: 'Availability freshness',
  model_divergence: 'Model agreement',
  pts_last10: 'Points (last 10)',
  reb_last10: 'Rebounds (last 10)',
  ast_last10: 'Assists (last 10)',
  fg3_pct_last10: '3PT% (last 10)',
  fg_pct_last10: 'FG% (last 10)',
  ft_pct_last10: 'FT% (last 10)',
  min_last10: 'Minutes (last 10)',
  plus_minus_last10: 'Point margin (last 10)',
  plus_minus_last5: 'Point margin (last 5)',
  pts_last5: 'Points (last 5)',
  reb_last5: 'Rebounds (last 5)',
  ast_last5: 'Assists (last 5)',
  fg3_pct_last5: '3PT% (last 5)',
  fg_pct_last5: 'FG% (last 5)',
  ft_pct_last5: 'FT% (last 5)',
  win_streak: 'Win streak',
  back_to_back: 'Back-to-back',
  travel_distance: 'Travel distance',
  timezone_shift: 'Time-zone shift',
  rest_days: 'Rest days',
  injury_impact: 'Injury impact',
  fatigue_index: 'Fatigue',
  home_advantage: 'Home advantage',
  pace: 'Pace',
  offensive_rating: 'Offensive rating',
  defensive_rating: 'Defensive rating',
  net_rating: 'Net rating',
  win_pct: 'Win percentage',
  elo: 'Team strength (Elo)',
  spread: 'Spread',
  positive: 'Positive',
  negative: 'Negative',
  neutral: 'Neutral',
  high_drift: 'Elevated drift',
  low_drift: 'Stable',
  ok: 'OK',
  stale: 'Stale',
}

function titleCaseToken(token: string): string {
  if (!token) return ''
  if (/^\d+$/.test(token)) return token
  const lower = token.toLowerCase()
  if (lower === 'pts') return 'PTS'
  if (lower === 'reb') return 'REB'
  if (lower === 'ast') return 'AST'
  if (lower === 'stl') return 'STL'
  if (lower === 'blk') return 'BLK'
  if (lower === 'min') return 'MIN'
  if (lower === 'fg') return 'FG'
  if (lower === 'ft') return 'FT'
  if (lower === 'ci') return 'CI'
  if (lower === 'std') return 'Std'
  return token.charAt(0).toUpperCase() + token.slice(1).toLowerCase()
}

export function humanizeKey(raw: unknown, fallback = 'Item'): string {
  if (raw == null) return fallback
  if (typeof raw === 'number' || typeof raw === 'boolean') return String(raw)
  if (typeof raw !== 'string') {
    try {
      return humanizeKey(JSON.stringify(raw), fallback)
    } catch {
      return fallback
    }
  }
  const text = raw.trim()
  if (!text) return fallback
  if (KNOWN[text]) return KNOWN[text]
  const lower = text.toLowerCase()
  if (KNOWN[lower]) return KNOWN[lower]
  // Game-model inputs: "<feature>_diff" is home minus away; "home_<feature>" / "away_<feature>" is one side.
  if (lower.endsWith('_diff')) return `${humanizeKey(lower.slice(0, -5), fallback)} edge (home − away)`
  const side = /^(home|away)_(.+)$/.exec(lower)
  if (side && KNOWN[side[2]]) return `${side[1] === 'home' ? 'Home' : 'Away'} ${KNOWN[side[2]].toLowerCase()}`

  const spaced = text
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .replace(/[_.-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()

  if (KNOWN[spaced.toLowerCase().replace(/\s+/g, '_')]) {
    return KNOWN[spaced.toLowerCase().replace(/\s+/g, '_')]
  }

  return spaced
    .split(' ')
    .map(titleCaseToken)
    .join(' ')
}

export function humanizeImpact(raw: unknown): string {
  const text = typeof raw === 'string' ? raw.trim() : raw == null ? '' : String(raw)
  if (!text) return ''
  const mapped = KNOWN[text.toLowerCase()]
  if (mapped) return mapped
  return humanizeKey(text, text)
}
