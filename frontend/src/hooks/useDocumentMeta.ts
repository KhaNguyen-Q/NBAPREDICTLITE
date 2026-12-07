import { useEffect } from 'react'

const SITE_URL = 'https://nbapredictlite.vercel.app'
const DEFAULT_TITLE = 'Court Oracle · NBA'
const DEFAULT_DESCRIPTION =
  'Court Oracle — NBA prediction slate with win probabilities, players, and explainability.'

function setMeta(selector: string, attr: 'name' | 'property', key: string, content: string) {
  let el = document.head.querySelector<HTMLMetaElement>(selector)
  if (!el) {
    el = document.createElement('meta')
    el.setAttribute(attr, key)
    document.head.appendChild(el)
  }
  el.setAttribute('content', content)
}

/** Per-route title, description, canonical URL and the matching og: / twitter: tags. */
export function useDocumentMeta({
  title,
  description = DEFAULT_DESCRIPTION,
  path,
}: {
  title?: string
  description?: string
  /** Canonical path; omit to use the current pathname (search params are dropped). */
  path?: string
}) {
  useEffect(() => {
    const fullTitle = title ? `${title} · Court Oracle` : DEFAULT_TITLE
    const url = `${SITE_URL}${path ?? window.location.pathname}`
    document.title = fullTitle
    setMeta('meta[name="description"]', 'name', 'description', description)
    setMeta('meta[property="og:title"]', 'property', 'og:title', fullTitle)
    setMeta('meta[property="og:description"]', 'property', 'og:description', description)
    setMeta('meta[property="og:url"]', 'property', 'og:url', url)
    setMeta('meta[name="twitter:title"]', 'name', 'twitter:title', fullTitle)
    setMeta('meta[name="twitter:description"]', 'name', 'twitter:description', description)
    let canonical = document.head.querySelector<HTMLLinkElement>('link[rel="canonical"]')
    if (!canonical) {
      canonical = document.createElement('link')
      canonical.rel = 'canonical'
      document.head.appendChild(canonical)
    }
    canonical.href = url
  }, [title, description, path])
}
