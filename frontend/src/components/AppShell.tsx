import { useRef } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { AnimatedThemeToggler } from './ui/animated-theme-toggler'
import LatestNewsWidget from './LatestNewsWidget'
import SiteFooter from './SiteFooter'
import StandingsWidget from './StandingsWidget'
import { DESKTOP_SHELL_MQ, useBidirectionalSticky } from '../hooks/useBidirectionalSticky'

export default function AppShell({
  children,
  rightRail,
}: {
  children: React.ReactNode
  rightRail?: React.ReactNode
}) {
  const { pathname } = useLocation()
  const onHome = pathname === '/'
  const railInnerRef = useRef<HTMLDivElement>(null)
  useBidirectionalSticky(railInnerRef, {
    offsetTop: 12,
    offsetBottom: 16,
    mediaQuery: DESKTOP_SHELL_MQ,
  })

  return (
    <div className="app-frame">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <a className="skip-link" href="#prediction-context">
        Skip to sidebar
      </a>
      <div className="x-shell">
        <aside className="x-nav" aria-label="Primary">
          <div className="x-nav-top">
            <Link to="/" className="x-brand" aria-label="Court Oracle home">
              <img
                className="x-brand-mark"
                src="/brand/court-oracle-mark.png"
                alt=""
                width={34}
                height={34}
                decoding="async"
              />
              <span className="x-brand-text">Court Oracle</span>
            </Link>
          </div>
          <nav className="x-nav-links">
            <Link to="/" className={onHome ? 'active' : undefined}>
              <span className="nav-ico" aria-hidden>
                ⌂
              </span>
              Slate
            </Link>
            <p className="nav-caption">Pick any game on the slate to see its prediction.</p>
          </nav>
          <div className="x-nav-standings">
            <StandingsWidget />
          </div>
          <p className="x-nav-foot">NBA predictions · FastAPI</p>
        </aside>

        <main className="x-main" id="main-content" tabIndex={-1}>
          <header className="shell-header">
            <AnimatedThemeToggler className="shell-theme-toggle" />
          </header>
          {children}
        </main>

        <aside className="x-rail" id="prediction-context" aria-label="Prediction context" tabIndex={-1}>
          <div className="x-rail-inner" ref={railInnerRef}>
            {rightRail ?? (
              <>
                <LatestNewsWidget />
                <div className="rail-card">
                  <h2>About</h2>
                  <p>
                    Win probabilities, player tables, and explainability from the shared prediction API.
                  </p>
                </div>
              </>
            )}
          </div>
        </aside>
      </div>
      <SiteFooter />
    </div>
  )
}
