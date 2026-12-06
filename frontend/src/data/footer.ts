/**
 * Editable site footer copy. Update strings/lists here — no layout changes needed.
 */
export interface FooterLink {
  label: string
  href: string
  external?: boolean
}

export interface FooterSocial {
  label: string
  href: string
  /** Simple text glyph or emoji stand-in; swap for icons later */
  icon: string
}

export const FOOTER_BRAND = 'Court Line'
export const FOOTER_TAGLINE = 'NBA slate predictions — win probs, players, and explainability.'
export const FOOTER_TRADEMARK = `© ${new Date().getFullYear()} Court Line. All rights reserved. Demo UI — not affiliated with the NBA.`

export const FOOTER_LINKS: FooterLink[] = [
  { label: 'Slate', href: '/' },
  { label: 'Privacy', href: '/privacy' },
  { label: 'Terms', href: '/terms' },
]

// Only real destinations. Add X / email here once the project has real accounts.
export const FOOTER_SOCIAL: FooterSocial[] = [
  { label: 'GitHub', href: 'https://github.com/KhaNguyen-Q/NBAPREDICTLITE', icon: '⌥' },
]
