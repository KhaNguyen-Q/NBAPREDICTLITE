import { Link } from 'react-router-dom'
import AppShell from '../components/AppShell'
import { useDocumentMeta } from '../hooks/useDocumentMeta'

/** Client-side fallback for unknown routes. Direct hits get public/404.html with HTTP 404. */
export default function NotFound() {
  useDocumentMeta({ title: 'Page not found' })
  return (
    <AppShell>
      <div className="feed">
        <section className="live-panel" aria-labelledby="not-found-title">
          <div className="live-panel-head">
            <h1 id="not-found-title">Page not found</h1>
          </div>
          <div className="status status-with-action">
            <p>That page doesn’t exist.</p>
            <Link className="ghost-btn" to="/">
              Back to the slate
            </Link>
          </div>
        </section>
      </div>
    </AppShell>
  )
}
