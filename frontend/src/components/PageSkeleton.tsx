import { cn } from '../lib/utils'
import { Skeleton } from './ui/skeleton'

/** Full-app loading root shaped like Court Oracle (nav + feed + rail). */
export function PageSkeleton({
  variant = 'home',
  className,
}: {
  variant?: 'home' | 'detail' | 'boot'
  className?: string
}) {
  return (
    <div
      className={cn('x-shell page-skeleton', className)}
      aria-busy="true"
      aria-live="polite"
      aria-label="Loading"
    >
      <aside className="x-nav sk-nav" aria-hidden>
        <div className="x-nav-top">
          <div className="x-brand">
            <Skeleton className="sk-circle sk-brand" />
            <Skeleton className="sk-line sk-w-24" />
          </div>
        </div>
        <div className="x-nav-links">
          {[1, 2].map((i) => (
            <div className="sk-nav-link" key={i}>
              <Skeleton className="sk-box sk-5" />
              <Skeleton className="sk-line sk-w-16" />
            </div>
          ))}
        </div>
        <div className="x-nav-standings" aria-hidden>
          <div className="rail-card standings-widget">
            <Skeleton className="sk-line sk-w-24" />
            <div className="pill-nav" style={{ marginTop: 8 }}>
              <Skeleton className="sk-pill sk-w-10" />
              <Skeleton className="sk-pill sk-w-10" />
              <Skeleton className="sk-pill sk-w-10" />
            </div>
            <div className="standings-skel" style={{ marginTop: 8 }}>
              {Array.from({ length: 9 }).map((_, i) => (
                <div className="standings-skel-row" key={`st-${i}`}>
                  <Skeleton className="sk-line sk-w-6" />
                  <span className="standings-team">
                    <Skeleton className="sk-circle sk-5" />
                    <Skeleton className="sk-line" />
                  </span>
                  <Skeleton className="sk-line sk-w-8" />
                  <Skeleton className="sk-line sk-w-8" />
                  <Skeleton className="sk-line sk-w-10" />
                  <Skeleton className="sk-line sk-w-8" />
                </div>
              ))}
            </div>
          </div>
        </div>
        <Skeleton className="sk-line sk-w-28 sk-nav-foot" />
      </aside>

      <main className="x-main">
        <header className="shell-header" aria-hidden>
          <Skeleton className="sk-circle sk-9" />
        </header>

        <div className="feed">
          <div className="search-wrap" aria-hidden>
            <Skeleton className="sk-search" />
          </div>

          <header className="hub-header" aria-hidden>
            <Skeleton className="sk-title" />
            <div className="pill-nav">
              <Skeleton className="sk-pill sk-w-20" />
              <Skeleton className="sk-pill sk-w-16" />
            </div>
          </header>

          {variant === 'detail' ? <DetailFeedSkeleton /> : <HomeFeedSkeleton />}
        </div>
      </main>

      <aside className="x-rail" aria-hidden>
        <div className="x-rail-inner">
          <RailCardSkeleton lines={2} />
          <RailTableSkeleton />
          <RailListSkeleton rows={4} />
          <RailListSkeleton rows={3} />
        </div>
      </aside>
    </div>
  )
}

export function ScoreStripSkeleton() {
  return (
    <section className="score-strip-wrap score-strip-skel" aria-hidden aria-busy="true">
      <div className="score-strip" style={{ minHeight: 'var(--score-strip-h)' }}>
        {Array.from({ length: 6 }).map((_, i) => (
          <div className="sk-score-card" key={`sc-${i}`}>
            <Skeleton className="sk-score-half" />
            <Skeleton className="sk-score-half" />
            <div className="sk-score-foot">
              <Skeleton className="sk-line sk-w-14" />
              <Skeleton className="sk-line sk-w-10" />
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}

export function GameListSkeleton() {
  return (
    <section className="live-panel live-panel-skel" aria-hidden aria-busy="true">
      <div className="live-panel-head">
        <Skeleton className="sk-line sk-w-24" />
      </div>
      <ul className="live-list sk-live-list">
        {Array.from({ length: 8 }).map((_, i) => (
          <li key={`g-${i}`} className="sk-live-row">
            <div className="sk-live-teams">
              <div className="sk-live-team">
                <Skeleton className="sk-circle sk-7" />
                <Skeleton className="sk-line" />
              </div>
              <div className="sk-live-team">
                <Skeleton className="sk-circle sk-7" />
                <Skeleton className="sk-line" />
              </div>
            </div>
            <div className="sk-live-meta">
              <Skeleton className="sk-line sk-w-14" />
              <Skeleton className="sk-pill sk-w-16" />
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}

function HomeFeedSkeleton() {
  return (
    <>
      <ScoreStripSkeleton />
      <GameListSkeleton />
    </>
  )
}

export function DetailFeedSkeleton() {
  return (
    <>
      <nav className="crumb" aria-hidden>
        <Skeleton className="sk-line sk-w-16" />
      </nav>
      <header className="match-header" aria-hidden>
        <Skeleton className="sk-line sk-w-20" />
        <div className="match-teams sk-match">
          <div className="match-side">
            <Skeleton className="sk-circle sk-12" />
            <div className="v-skel-stack">
              <Skeleton className="sk-line sk-w-10" />
              <Skeleton className="sk-line sk-w-32" />
            </div>
          </div>
          <Skeleton className="sk-line sk-w-6" />
          <div className="match-side">
            <Skeleton className="sk-circle sk-12" />
            <div className="v-skel-stack">
              <Skeleton className="sk-line sk-w-10" />
              <Skeleton className="sk-line sk-w-32" />
            </div>
          </div>
        </div>
      </header>

      <section className="prob-grid" aria-hidden>
        {Array.from({ length: 3 }).map((_, i) => (
          <div className="prob-card sk-prob" key={`p-${i}`}>
            <Skeleton className="sk-line sk-w-20" />
            <Skeleton className="sk-line sk-title sk-w-16" />
            <Skeleton className="sk-line sk-w-24" />
          </div>
        ))}
      </section>

      <section className="brief" aria-hidden>
        <Skeleton className="sk-line sk-w-24" />
        <Skeleton className="sk-line sk-block" />
        <Skeleton className="sk-line sk-block" />
        <Skeleton className="sk-line sk-w-48" />
      </section>
    </>
  )
}

function RailCardSkeleton({ lines = 2 }: { lines?: number }) {
  return (
    <div className="rail-card">
      <Skeleton className="sk-line sk-w-20" />
      {Array.from({ length: lines }).map((_, i) => (
        <Skeleton className="sk-line sk-block" key={i} style={{ marginTop: 10 }} />
      ))}
    </div>
  )
}

function RailTableSkeleton() {
  return (
    <div className="rail-card">
      <div className="widget-head">
        <Skeleton className="sk-line sk-w-28" />
        <Skeleton className="sk-pill sk-w-28" />
      </div>
      {Array.from({ length: 6 }).map((_, i) => (
        <div className="sk-stand-row" key={i}>
          <Skeleton className="sk-line sk-w-6" />
          <Skeleton className="sk-circle sk-6" />
          <Skeleton className="sk-line grow" />
          <Skeleton className="sk-line sk-w-8" />
          <Skeleton className="sk-line sk-w-8" />
        </div>
      ))}
    </div>
  )
}

function RailListSkeleton({ rows = 4 }: { rows?: number }) {
  return (
    <div className="rail-card">
      <div className="widget-head">
        <Skeleton className="sk-line sk-w-32" />
        <Skeleton className="sk-pill sk-w-24" />
      </div>
      {Array.from({ length: rows }).map((_, i) => (
        <div className="sk-pred-row" key={i}>
          <Skeleton className="sk-line sk-w-6" />
          <div className="v-skel-stack grow">
            <Skeleton className="sk-line sk-w-28" />
            <Skeleton className="sk-line sk-w-20" />
          </div>
          <Skeleton className="sk-box sk-10" />
        </div>
      ))}
    </div>
  )
}

export default PageSkeleton
