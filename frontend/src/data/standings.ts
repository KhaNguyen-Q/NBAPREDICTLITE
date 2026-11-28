import type { Conference } from '../teams'

export interface StandingRow {
  abbr: string
  wins: number
  losses: number
  conference: Conference
}

/** Fallback standings when no API endpoint exists. Sensible mid-season-ish sample. */
export const FALLBACK_STANDINGS: StandingRow[] = [
  // East
  { abbr: 'PHI', wins: 16, losses: 4, conference: 'East' },
  { abbr: 'ATL', wins: 12, losses: 6, conference: 'East' },
  { abbr: 'DET', wins: 12, losses: 6, conference: 'East' },
  { abbr: 'BOS', wins: 12, losses: 7, conference: 'East' },
  { abbr: 'NYK', wins: 11, losses: 7, conference: 'East' },
  { abbr: 'ORL', wins: 11, losses: 8, conference: 'East' },
  { abbr: 'CLE', wins: 10, losses: 8, conference: 'East' },
  { abbr: 'MIL', wins: 10, losses: 9, conference: 'East' },
  { abbr: 'MIA', wins: 9, losses: 9, conference: 'East' },
  { abbr: 'CHI', wins: 9, losses: 10, conference: 'East' },
  { abbr: 'IND', wins: 8, losses: 10, conference: 'East' },
  { abbr: 'TOR', wins: 7, losses: 11, conference: 'East' },
  { abbr: 'BKN', wins: 6, losses: 12, conference: 'East' },
  { abbr: 'CHA', wins: 5, losses: 13, conference: 'East' },
  { abbr: 'WAS', wins: 3, losses: 15, conference: 'East' },
  // West
  { abbr: 'OKC', wins: 17, losses: 3, conference: 'West' },
  { abbr: 'HOU', wins: 14, losses: 5, conference: 'West' },
  { abbr: 'DEN', wins: 13, losses: 6, conference: 'West' },
  { abbr: 'MIN', wins: 12, losses: 6, conference: 'West' },
  { abbr: 'LAL', wins: 12, losses: 7, conference: 'West' },
  { abbr: 'GSW', wins: 11, losses: 8, conference: 'West' },
  { abbr: 'DAL', wins: 11, losses: 8, conference: 'West' },
  { abbr: 'MEM', wins: 10, losses: 9, conference: 'West' },
  { abbr: 'PHX', wins: 10, losses: 9, conference: 'West' },
  { abbr: 'LAC', wins: 9, losses: 9, conference: 'West' },
  { abbr: 'SAC', wins: 8, losses: 10, conference: 'West' },
  { abbr: 'SAS', wins: 8, losses: 11, conference: 'West' },
  { abbr: 'POR', wins: 7, losses: 12, conference: 'West' },
  { abbr: 'NOP', wins: 5, losses: 13, conference: 'West' },
  { abbr: 'UTA', wins: 4, losses: 14, conference: 'West' },
]

export function pctOf(wins: number, losses: number): number {
  const t = wins + losses
  return t === 0 ? 0 : wins / t
}

export function formatPct(wins: number, losses: number): string {
  return pctOf(wins, losses).toFixed(3).replace(/^0/, '')
}

export function gamesBehind(leader: StandingRow, row: StandingRow): number {
  return (leader.wins - row.wins + (row.losses - leader.losses)) / 2
}

export function rankedStandings(
  rows: StandingRow[],
  conf: 'East' | 'West' | 'All',
): StandingRow[] {
  const filtered = conf === 'All' ? rows : rows.filter((r) => r.conference === conf)
  return [...filtered].sort((a, b) => {
    const d = pctOf(b.wins, b.losses) - pctOf(a.wins, a.losses)
    if (d !== 0) return d
    return b.wins - a.wins
  })
}
