export interface NewsItem {
  id: string
  title: string
  date: string
  url: string
  /** Team abbr for logo/avatar fallback */
  teamAbbr?: string
  /** Optional ESPN player headshot id */
  playerId?: number
}

/** Curated NBA headlines with real-looking destinations (open in new tab). */
export const LATEST_NEWS: NewsItem[] = [
  {
    id: '1',
    title: 'Magic visit Wizards in a Southeast rematch with pace on the line',
    date: '2026-11-28',
    url: 'https://www.nba.com/news',
    teamAbbr: 'ORL',
    playerId: 4278073,
  },
  {
    id: '2',
    title: 'Eastern race tightens as 76ers keep rolling at the top',
    date: '2026-11-28',
    url: 'https://www.espn.com/nba/',
    teamAbbr: 'PHI',
    playerId: 4432166,
  },
  {
    id: '3',
    title: 'Thunder set the West pace; rest and defense still the story',
    date: '2026-11-27',
    url: 'https://www.nba.com/stats',
    teamAbbr: 'OKC',
    playerId: 4278508,
  },
  {
    id: '4',
    title: 'Injury watch: key wings listed as questionable ahead of weekend slate',
    date: '2026-11-27',
    url: 'https://www.espn.com/nba/injuries',
    teamAbbr: 'LAL',
    playerId: 1966,
  },
  {
    id: '5',
    title: 'Nuggets look to stabilize rotation after a stretch of close games',
    date: '2026-11-26',
    url: 'https://www.nba.com/news/category/power-rankings',
    teamAbbr: 'DEN',
    playerId: 203999,
  },
]

export function formatNewsDate(iso: string): string {
  const d = new Date(`${iso}T12:00:00`)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}
