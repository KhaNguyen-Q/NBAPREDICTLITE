import { Link } from 'react-router-dom'
import AppShell from '../components/AppShell'
import LatestNewsWidget from '../components/LatestNewsWidget'
import { useDocumentMeta } from '../hooks/useDocumentMeta'

export default function Privacy() {
  useDocumentMeta({ title: 'Privacy', description: 'Privacy policy for Court Oracle, an NBA prediction demo.' })
  return (
    <AppShell
      rightRail={
        <>
          <LatestNewsWidget />
          <div className="rail-card">
            <h2>Legal</h2>
            <p className="muted">
              Privacy policy for Court Oracle’s demo prediction product.
            </p>
          </div>
        </>
      }
    >
      <article className="legal-page feed">
        <nav className="crumb">
          <Link to="/">← Slate</Link>
        </nav>
        <h1>Privacy</h1>
        <p className="lede">Last updated {new Date().toLocaleDateString(undefined, { month: 'long', day: 'numeric', year: 'numeric' })}</p>

        <section>
          <h2>What Court Oracle is</h2>
          <p>
            Court Oracle is a demonstration NBA prediction dashboard. It shows scheduled games,
            live scores from public sports feeds, and model-based win probabilities and player
            projections. It is not an official NBA product and is not a gambling service.
          </p>
        </section>

        <section>
          <h2>Information we process</h2>
          <ul>
            <li>
              <strong>Usage in your browser:</strong> theme preference and a short-lived boot flag
              may be stored in session or local storage so the UI remembers light/dark mode and
              loading behavior.
            </li>
            <li>
              <strong>Requests you make:</strong> when you open a game, your browser calls our
              prediction API with team and game identifiers you selected. We do not require an
              account.
            </li>
            <li>
              <strong>Public sports data:</strong> schedules, standings, scores, and player photos
              come from public or licensed sports data sources (for example NBA CDN headshots and
              ESPN public scoreboard endpoints when configured).
            </li>
          </ul>
        </section>

        <section>
          <h2>What we do not collect</h2>
          <p>
            Court Oracle’s demo UI does not ask for your name, email, payment details, or betting
            account credentials. We do not sell personal information. Server logs may retain
            standard request metadata (time, path, IP as seen by the host) for reliability and
            abuse prevention.
          </p>
        </section>

        <section>
          <h2>Cookies and similar tech</h2>
          <p>
            Beyond optional local/session storage for theme and first-load experience, the demo
            does not set advertising cookies. Third-party image or news links you open may set
            their own cookies under those sites’ policies.
          </p>
        </section>

        <section>
          <h2>Contact</h2>
          <p>
            Questions about this demo’s privacy practices can be sent via the contact link in the
            site footer. If you self-host Court Oracle, your deployment’s privacy obligations are
            yours to define.
          </p>
        </section>
      </article>
    </AppShell>
  )
}
