import { Link } from 'react-router-dom'
import AppShell from '../components/AppShell'
import LatestNewsWidget from '../components/LatestNewsWidget'
import { useDocumentMeta } from '../hooks/useDocumentMeta'

export default function Terms() {
  useDocumentMeta({ title: 'Terms', description: 'Terms of use for Court Oracle, an NBA prediction demo.' })
  return (
    <AppShell
      rightRail={
        <>
          <LatestNewsWidget />
          <div className="rail-card">
            <h2>Legal</h2>
            <p className="muted">Terms of use for the Court Oracle demo.</p>
          </div>
        </>
      }
    >
      <article className="legal-page feed">
        <nav className="crumb">
          <Link to="/">← Slate</Link>
        </nav>
        <h1>Terms of use</h1>
        <p className="lede">Last updated {new Date().toLocaleDateString(undefined, { month: 'long', day: 'numeric', year: 'numeric' })}</p>

        <section>
          <h2>Acceptance</h2>
          <p>
            By using Court Oracle you agree to these terms. If you do not agree, do not use the
            demo. Court Oracle provides experimental sports analytics for education and product
            exploration.
          </p>
        </section>

        <section>
          <h2>Not official · not advice</h2>
          <p>
            Court Oracle is not affiliated with, endorsed by, or sponsored by the National Basketball
            Association or its teams. Predictions, projections, and “fair” moneylines are model
            outputs for illustration only. They are not betting advice, financial advice, or a
            guarantee of future results.
          </p>
        </section>

        <section>
          <h2>Acceptable use</h2>
          <ul>
            <li>Do not abuse the API with automated scraping that harms service availability.</li>
            <li>Do not misrepresent Court Oracle outputs as official NBA statistics or odds.</li>
            <li>Do not use the demo to violate applicable laws in your jurisdiction.</li>
          </ul>
        </section>

        <section>
          <h2>Data and availability</h2>
          <p>
            Schedules, live scores, and photos depend on upstream providers and local data files.
            Features may be delayed, incomplete, or unavailable. We may change or discontinue the
            demo without notice.
          </p>
        </section>

        <section>
          <h2>Disclaimer of warranties</h2>
          <p>
            The service is provided “as is” without warranties of any kind, express or implied,
            including accuracy, merchantability, or fitness for a particular purpose.
          </p>
        </section>

        <section>
          <h2>Limitation of liability</h2>
          <p>
            To the fullest extent permitted by law, Court Oracle and its contributors are not liable
            for any losses arising from use of predictions, downtime, or reliance on displayed
            odds-style figures.
          </p>
        </section>

        <section>
          <h2>Contact</h2>
          <p>
            For questions about these terms, use the contact option in the footer. Self-hosted
            deployments should publish their own terms as needed.
          </p>
        </section>
      </article>
    </AppShell>
  )
}
