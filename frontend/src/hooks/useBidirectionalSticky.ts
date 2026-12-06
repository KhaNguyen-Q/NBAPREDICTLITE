import { useLayoutEffect, type RefObject } from 'react'

export type BidirectionalStickyOptions = {
  /** Distance from the viewport top when the rail sticks on the way up. */
  offsetTop?: number
  /** Distance from the viewport bottom when the rail sticks on the way down. */
  offsetBottom?: number
  /** When set, the behavior is only active while this media query matches. */
  mediaQuery?: string
  enabled?: boolean
}

type Mode = 'start' | 'end' | 'free'

function resetStyles(el: HTMLElement) {
  el.style.position = ''
  el.style.top = ''
  el.style.bottom = ''
  el.style.transform = ''
  el.removeAttribute('data-sticky-mode')
}

function parentContentTop(parent: HTMLElement, parentRect: DOMRect) {
  const padTop = parseFloat(getComputedStyle(parent).paddingTop) || 0
  return parentRect.top + parent.clientTop + padTop
}

/**
 * X-style bidirectional sticky for a column that is shorter or taller than the viewport.
 *
 * The document is the only scroller. A tall rail moves with the page until its
 * bottom hits the viewport, then sticks; scrolling up releases it immediately
 * until its top hits `offsetTop`. A rail that fits stays sticky at the top.
 * No scroll hijacking — only position/top are updated.
 */
export function useBidirectionalSticky(
  ref: RefObject<HTMLElement | null>,
  options: BidirectionalStickyOptions = {},
) {
  const { offsetTop = 12, offsetBottom = 16, mediaQuery, enabled = true } = options

  useLayoutEffect(() => {
    const el = ref.current
    if (!el || !enabled) {
      if (el) resetStyles(el)
      return
    }

    const parent = el.parentElement
    if (!parent) return

    const mq = mediaQuery ? window.matchMedia(mediaQuery) : null
    let mode: Mode = 'free'
    let lastScrollY = window.scrollY
    let raf = 0
    let attached = false

    const setStart = () => {
      mode = 'start'
      el.style.position = 'sticky'
      el.style.top = `${offsetTop}px`
      el.style.bottom = 'auto'
      el.style.transform = 'none'
      el.setAttribute('data-sticky-mode', 'start')
    }

    const setEnd = () => {
      mode = 'end'
      const top = window.innerHeight - el.offsetHeight - offsetBottom
      el.style.position = 'sticky'
      el.style.top = `${top}px`
      el.style.bottom = 'auto'
      el.style.transform = 'none'
      el.setAttribute('data-sticky-mode', 'end')
    }

    const setFree = (visualOffset: number) => {
      mode = 'free'
      const max = Math.max(0, parent.clientHeight - el.offsetHeight)
      const next = Math.min(Math.max(0, visualOffset), max)
      el.style.position = 'relative'
      el.style.top = `${next}px`
      el.style.bottom = 'auto'
      el.style.transform = 'none'
      el.setAttribute('data-sticky-mode', 'free')
    }

    const update = () => {
      raf = 0
      if (mq && !mq.matches) return

      const scrollY = window.scrollY
      const viewportH = window.innerHeight
      const elH = el.offsetHeight
      const parentH = parent.clientHeight
      const delta = scrollY - lastScrollY

      if (elH + offsetTop + offsetBottom <= viewportH) {
        setStart()
        lastScrollY = scrollY
        return
      }

      if (parentH <= elH + 1) {
        setFree(0)
        lastScrollY = scrollY
        return
      }

      const rect = el.getBoundingClientRect()
      const parentRect = parent.getBoundingClientRect()
      const naturalOffset = rect.top - parentContentTop(parent, parentRect)

      // A tall rail at the top of its column must not use sticky-start,
      // or the lower widgets would never scroll into view.
      if (mode === 'start' && parentRect.top >= offsetTop - 1) {
        setFree(0)
        lastScrollY = scrollY
        return
      }

      if (delta > 0) {
        if (mode === 'start') setFree(naturalOffset)
        if (mode === 'free' && rect.bottom <= viewportH - offsetBottom + 1) setEnd()
      } else if (delta < 0) {
        if (mode === 'end') setFree(naturalOffset)
        if (mode === 'free' && rect.top >= offsetTop - 1) setStart()
      } else if (mode === 'end') {
        setEnd()
      }

      lastScrollY = scrollY
    }

    const onScrollOrResize = () => {
      if (!raf) raf = window.requestAnimationFrame(update)
    }

    const ro = new ResizeObserver(onScrollOrResize)

    const attach = () => {
      if (attached) return
      attached = true
      lastScrollY = window.scrollY
      if (el.offsetHeight + offsetTop + offsetBottom <= window.innerHeight) {
        setStart()
      } else {
        setFree(0)
      }
      window.addEventListener('scroll', onScrollOrResize, { passive: true })
      window.addEventListener('resize', onScrollOrResize)
      ro.observe(el)
      ro.observe(parent)
    }

    const detach = () => {
      if (!attached) return
      attached = false
      window.removeEventListener('scroll', onScrollOrResize)
      window.removeEventListener('resize', onScrollOrResize)
      ro.disconnect()
      if (raf) {
        window.cancelAnimationFrame(raf)
        raf = 0
      }
      resetStyles(el)
    }

    const syncMq = () => {
      if (mq && !mq.matches) detach()
      else attach()
    }

    syncMq()
    mq?.addEventListener('change', syncMq)

    return () => {
      mq?.removeEventListener('change', syncMq)
      detach()
    }
  }, [ref, offsetTop, offsetBottom, mediaQuery, enabled])
}

export const DESKTOP_SHELL_MQ = '(min-width: 901px)'
