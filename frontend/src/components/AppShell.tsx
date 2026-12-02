import { Link, useLocation } from 'react-router-dom'
import { getApiBaseUrl } from '../api'
import { AnimatedThemeToggler } from './ui/animated-theme-toggler'
import LatestNewsWidget from './LatestNewsWidget'
import SiteFooter from './SiteFooter'
import StandingsWidget from './StandingsWidget'

export default function AppShell({
  children,
  rightRail,
}: {
  children: React.ReactNode
  rightRail?: React.ReactNode
}) {
  const { pathname } = useLocation()
  const onHome = pathname === '/'

  return (
    <div className="app-frame">
      <div className="x-shell">
        <aside className="x-nav" aria-label="Primary">
          <div className="x-nav-top">
            <Link to="/" className="x-brand" aria-label="Court Line home">
              <span className="x-brand-mark" aria-hidden>
                CL
              </span>
              <span className="x-brand-text">Court Line</span>
            </Link>
          </div>
          <nav className="x-nav-links">
            <Link to="/" className={onHome ? 'active' : undefined}>
              <span className="nav-ico" aria-hidden>
                ⌂
              </span>
              Slate
            </Link>
            <p className="nav-hint" title="Open any game row on the slate to run a prediction">
              <span className="nav-ico" aria-hidden>
                ◈
              </span>
              <span>
                Predict
                <span className="nav-hint-sub">via slate</span>
              </span>
            </p>
          </nav>
          <div className="x-nav-standings">
            <StandingsWidget />
          </div>
          <p className="x-nav-foot">NBA predictions · FastAPI</p>
        </aside>

        <main className="x-main">
          <header className="shell-header">
            <p className="shell-header-label">Court Line</p>
            <AnimatedThemeToggler className="shell-theme-toggle" />
          </header>
          {children}
        </main>

        <aside className="x-rail" aria-label="Prediction context">
          {rightRail ?? (
            <>
              <LatestNewsWidget />
              <div className="rail-card">
                <h2>About</h2>
                <p>
                  Win probabilities, player tables, and explainability from the shared prediction API.
                </p>
                <p className="rail-meta">API {getApiBaseUrl()}</p>
              </div>
            </>
          )}
        </aside>
      </div>
      <SiteFooter />
    </div>
  )
}
