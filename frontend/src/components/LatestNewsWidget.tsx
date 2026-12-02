import { ChevronRight } from 'lucide-react'
import { formatNewsDate, LATEST_NEWS } from '../data/news'
import PlayerAvatar from './PlayerAvatar'

export default function LatestNewsWidget() {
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
      <p className="rail-meta news-cached">Cached headlines · refreshed for today’s slate</p>

      <ul className="news-list">
        {LATEST_NEWS.map((item) => (
          <li key={item.id}>
            <a
              className="news-row"
              href={item.url}
              target="_blank"
              rel="noreferrer"
            >
              <div className="news-copy">
                <p className="news-title">{item.title}</p>
                <p className="news-date">{formatNewsDate(item.daysAgo)}</p>
              </div>
              <PlayerAvatar
                name={item.title.split(' ').slice(0, 2).join(' ')}
                teamAbbr={item.teamAbbr}
                playerId={item.playerId}
                size={52}
              />
            </a>
          </li>
        ))}
      </ul>
    </section>
  )
}
