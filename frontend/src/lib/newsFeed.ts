export interface NewsHeadline {
  id: string
  title: string
  url: string
  source?: string | null
  published_at_utc?: string | null
  team_abbr?: string | null
}

export interface NewsSnapshot {
  generated_at_utc?: string | null
  source?: string | null
  items?: NewsHeadline[]
  available?: boolean
}

export interface NewsFeed {
  items: NewsHeadline[]
  updatedAt: string | null
  source: string | null
}

/** Keep only well-formed headlines with http(s) article links. */
export function normalizeNewsSnapshot(payload: unknown): NewsFeed | null {
  if (!payload || typeof payload !== 'object') return null
  const snap = payload as NewsSnapshot
  if (!Array.isArray(snap.items)) return null
  const items: NewsHeadline[] = []
  for (const raw of snap.items) {
    if (!raw || typeof raw !== 'object') continue
    const title = typeof raw.title === 'string' ? raw.title.trim() : ''
    const url = typeof raw.url === 'string' ? raw.url.trim() : ''
    if (!title || !/^https?:\/\//i.test(url)) continue
    items.push({
      id: typeof raw.id === 'string' && raw.id ? raw.id : `news-${items.length + 1}`,
      title,
      url,
      source: raw.source ?? null,
      published_at_utc: raw.published_at_utc ?? null,
      team_abbr: raw.team_abbr ?? null,
    })
  }
  if (!items.length) return null
  return {
    items,
    updatedAt: typeof snap.generated_at_utc === 'string' ? snap.generated_at_utc : null,
    source: typeof snap.source === 'string' ? snap.source : null,
  }
}

function sameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
}

/** Real publish time: "Today · 4:15 PM", "Yesterday · 6:53 PM", or "Dec 24 · 3:00 AM". */
export function formatPublished(iso: string | null | undefined, now = new Date()): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const time = d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
  if (sameDay(d, now)) return `Today · ${time}`
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  if (sameDay(d, yesterday)) return `Yesterday · ${time}`
  const date = d.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
  })
  return `${date} · ${time}`
}

/** Label under the heading. Never claims a refresh that did not happen. */
export function newsStatusLabel(feed: NewsFeed | null, state: 'loading' | 'ready' | 'unavailable', now = new Date()): string {
  if (state === 'loading') return 'Loading headlines…'
  if (!feed || state === 'unavailable') return 'Headlines unavailable right now'
  if (!feed.updatedAt) return 'Latest headlines'
  const updated = formatPublished(feed.updatedAt, now)
  return updated ? `Updated ${updated.charAt(0).toLowerCase()}${updated.slice(1)}` : 'Latest headlines'
}
