import { useCallback, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  FOOTER_BRAND,
  FOOTER_LINKS,
  FOOTER_SOCIAL,
  FOOTER_TAGLINE,
  FOOTER_TRADEMARK,
} from '../data/footer'
import { HOW_PREDICTIONS_SECTIONS, HOW_PREDICTIONS_TITLE } from '../data/howPredictions'
import Sheet from './Sheet'

export default function SiteFooter() {
  const [howOpen, setHowOpen] = useState(false)
  const closeHow = useCallback(() => setHowOpen(false), [])

  return (
    <>
      <footer className="site-footer" role="contentinfo">
        <div className="site-footer-inner">
          <div className="site-footer-brand">
            <p className="site-footer-name">{FOOTER_BRAND}</p>
            <p className="site-footer-tagline">{FOOTER_TAGLINE}</p>
            <button
              type="button"
              className="footer-how-btn"
              onClick={() => setHowOpen(true)}
            >
              How predictions work
            </button>
          </div>

          <nav className="site-footer-links" aria-label="Footer">
            {FOOTER_LINKS.map((link) =>
              link.external || link.href.startsWith('http') ? (
                <a
                  key={link.label}
                  href={link.href}
                  {...(link.external ? { target: '_blank', rel: 'noreferrer' } : {})}
                >
                  {link.label}
                </a>
              ) : (
                <Link key={link.label} to={link.href}>
                  {link.label}
                </Link>
              ),
            )}
          </nav>

          <div className="site-footer-social" aria-label="Social">
            {FOOTER_SOCIAL.map((item) => (
              <a
                key={item.label}
                href={item.href}
                target="_blank"
                rel="noreferrer"
                title={item.label}
                aria-label={item.label}
              >
                <span aria-hidden>{item.icon}</span>
              </a>
            ))}
          </div>
        </div>
        <p className="site-footer-legal">{FOOTER_TRADEMARK}</p>
      </footer>

      <Sheet open={howOpen} title={HOW_PREDICTIONS_TITLE} onClose={closeHow}>
        <div className="how-predictions">
          {HOW_PREDICTIONS_SECTIONS.map((section) => (
            <section key={section.heading}>
              <h3>{section.heading}</h3>
              <p>{section.body}</p>
            </section>
          ))}
        </div>
      </Sheet>
    </>
  )
}
