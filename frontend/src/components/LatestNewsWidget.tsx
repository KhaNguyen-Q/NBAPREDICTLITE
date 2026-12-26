import { useEffect, useState } from 'react'
import { ChevronRight } from 'lucide-react'
import { fetchNews } from '../api'
import { formatPublished, newsStatusLabel, type NewsFeed } from '../lib/newsFeed'
import PlayerAvatar from './PlayerAvatar'
import TeamLogo from './TeamLogo'

type LoadState = 'loading' | 'ready' | 'unavailable'

export default function LatestNewsWidget() {
  const [feed, setFeed] = useState<NewsFeed | null>(null)
  const [state, setState] = useState<LoadState>('loading')

  useEffect(() => {
    let cancelled = false
    fetchNews()
      .then((result) => {
        if (cancelled) return
        setFeed(result)
        setState(result ? 'ready' : 'unavailable')
      })
      .catch(() => {
        if (!cancelled) setState('unavailable')
      })
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <section className="rail-card widget-card news-widget" aria-label="Latest News">
      <div className="widget-head">
        <h2>Latest News</h2>
        <a
          className="widget-more"
          href="https://www.nba.com/news"
          target="_blank"
          rel="noreferrer"
          aria-label="More NBA news"
        >
          <ChevronRight size={18} />
        </a>
      </div>
      <p className="rail-meta news-cached">{newsStatusLabel(feed, state)}</p>

      {state === 'loading' ? (
        <p className="news-empty" aria-busy="true">Loading…</p>
      ) : feed ? (
        <ul className="news-list">
          {feed.items.map((item) => {
            const published = formatPublished(item.published_at_utc)
            return (
              <li key={item.id}>
                <a className="news-row" href={item.url} target="_blank" rel="noreferrer">
                  <div className="news-copy">
                    <p className="news-title">{item.title}</p>
                    <p className="news-date">
                      {[item.source, published].filter(Boolean).join(' · ')}
                    </p>
                  </div>
                  {item.team_abbr ? (
                    <span className="news-logo">
                      <TeamLogo abbr={item.team_abbr} size="lg" />
                    </span>
                  ) : (
                    <PlayerAvatar name={item.source || 'NBA'} size={52} />
                  )}
                </a>
              </li>
            )
          })}
        </ul>
      ) : (
        <p className="news-empty">No headlines to show yet. Check back after the next data refresh.</p>
      )}
    </section>
  )
}
