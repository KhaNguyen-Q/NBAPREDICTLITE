export interface NewsItem {
  id: string
  title: string
  /** Days behind "today" for display freshness (0 = today). */
  daysAgo: number
  url: string
  /** Team abbr for logo/avatar fallback */
  teamAbbr?: string
  /** NBA PERSON_ID for CDN headshot */
  playerId?: number
}

/** Curated NBA headlines with real-looking destinations (open in new tab). */
export const LATEST_NEWS: NewsItem[] = [
  {
    id: '1',
    title: 'Magic visit Wizards in a Southeast rematch with pace on the line',
    daysAgo: 0,
    url: 'https://www.nba.com/news',
    teamAbbr: 'ORL',
    playerId: 1630532,
  },
  {
    id: '2',
    title: 'Eastern race tightens as 76ers keep rolling at the top',
    daysAgo: 0,
    url: 'https://www.espn.com/nba/',
    teamAbbr: 'PHI',
    playerId: 1630178,
  },
  {
    id: '3',
    title: 'Thunder set the West pace; rest and defense still the story',
    daysAgo: 1,
    url: 'https://www.nba.com/stats',
    teamAbbr: 'OKC',
    playerId: 1631114,
  },
  {
    id: '4',
    title: 'Injury watch: key wings listed as questionable ahead of weekend slate',
    daysAgo: 1,
    url: 'https://www.espn.com/nba/injuries',
    teamAbbr: 'LAL',
    playerId: 2544,
  },
  {
    id: '5',
    title: 'Nuggets look to stabilize rotation after a stretch of close games',
    daysAgo: 2,
    url: 'https://www.nba.com/news/category/power-rankings',
    teamAbbr: 'DEN',
    playerId: 203999,
  },
]

export function newsItemDate(daysAgo: number, now = new Date()): Date {
  const d = new Date(now)
  d.setHours(12, 0, 0, 0)
  d.setDate(d.getDate() - Math.max(0, daysAgo))
  return d
}

export function formatNewsDate(daysAgo: number, now = new Date()): string {
  const d = newsItemDate(daysAgo, now)
  if (daysAgo <= 0) return 'Today'
  if (daysAgo === 1) return 'Yesterday'
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}
