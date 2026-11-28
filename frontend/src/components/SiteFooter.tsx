import { Link } from 'react-router-dom'
import {
  FOOTER_BRAND,
  FOOTER_LINKS,
  FOOTER_SOCIAL,
  FOOTER_TAGLINE,
  FOOTER_TRADEMARK,
} from '../data/footer'

export default function SiteFooter() {
  return (
    <footer className="site-footer" role="contentinfo">
      <div className="site-footer-inner">
        <div className="site-footer-brand">
          <p className="site-footer-name">{FOOTER_BRAND}</p>
          <p className="site-footer-tagline">{FOOTER_TAGLINE}</p>
        </div>

        <nav className="site-footer-links" aria-label="Footer">
          {FOOTER_LINKS.map((link) =>
            link.external || link.href.startsWith('#') || link.href.startsWith('http') ? (
              <a
                key={link.label}
                href={link.href}
                {...(link.external
                  ? { target: '_blank', rel: 'noreferrer' }
                  : {})}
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
  )
}
