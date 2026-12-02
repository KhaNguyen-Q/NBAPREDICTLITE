import { chromium } from 'playwright'
import { mkdirSync, copyFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const BASE = process.env.COURTLINE_URL || 'http://127.0.0.1:5173'
const STORE =
  process.env.COURTLINE_STORE ||
  'C:\\Users\\nguye\\AppData\\Local\\Cursor\\AgentStores\\cursor_agent_stores\\bc-40b9adbd-1bd7-4738-81a2-fc0265c60e70\\files'
const MEDIA = join(STORE, 'media')
const SELF = join(STORE, 'artifacts', 'cursor', 'stores', 'self', 'media')
mkdirSync(MEDIA, { recursive: true })
mkdirSync(SELF, { recursive: true })

function save(name, fromPath) {
  copyFileSync(fromPath, join(SELF, name))
}

async function measure(page) {
  return page.evaluate(() => {
    const box = (sel) => {
      const el = document.querySelector(sel)
      if (!el) return null
      const r = el.getBoundingClientRect()
      return { w: Math.round(r.width), h: Math.round(r.height) }
    }
    return {
      nav: box('.x-nav'),
      main: box('.x-main'),
      rail: box('.x-rail'),
      feed: box('.feed'),
      strip: box('.score-strip-wrap'),
      panel: box('.live-panel'),
      headerLabel: !!document.querySelector('.shell-header-label'),
      skStrip: !!document.querySelector('.sk-score-card'),
      skList: !!document.querySelector('.sk-live-row'),
      liveRows: document.querySelectorAll('.live-list .live-row').length,
    }
  })
}

async function main() {
  const browser = await chromium.launch({ headless: true })
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  await context.addInitScript(() => {
    try {
      sessionStorage.removeItem('courtline-boot-seen')
    } catch {
      /* ignore */
    }
  })

  const page = await context.newPage()
  await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded', timeout: 60000 })
  await page.waitForSelector('.score-strip-wrap, .sk-score-card', { timeout: 20000 })
  await page.waitForTimeout(350)
  const sk = await measure(page)
  console.log('skeleton', sk)
  const skPath = join(MEDIA, 'frontend-cls-fix-skeleton.png')
  await page.screenshot({ path: skPath, fullPage: false })
  save('frontend-cls-fix-skeleton.png', skPath)

  await page.waitForFunction(() => document.querySelectorAll('.live-list .live-row').length > 0, {
    timeout: 25000,
  })
  await page.waitForSelector('.score-strip .score-card, .score-strip .status', { timeout: 15000 })
  await page.waitForTimeout(400)
  const ld = await measure(page)
  console.log('loaded', ld)
  const ldPath = join(MEDIA, 'frontend-cls-fix-loaded.png')
  await page.screenshot({ path: ldPath, fullPage: false })
  save('frontend-cls-fix-loaded.png', ldPath)

  const page2 = await context.newPage()
  await page2.addInitScript(() => {
    try {
      sessionStorage.removeItem('courtline-boot-seen')
    } catch {
      /* ignore */
    }
  })
  await page2.goto(
    `${BASE}/game/22600297?home=1610612764&away=1610612753&model=champion`,
    { waitUntil: 'domcontentloaded', timeout: 60000 },
  )
  await page2.waitForTimeout(500)
  const dSk = await page2.evaluate(() => ({
    hasHomeListSk: !!document.querySelector('.sk-live-list'),
    hasDetailSk: !!document.querySelector('.sk-match, .detail-feed .match-header, .sk-prob'),
    navW: Math.round(document.querySelector('.x-nav').getBoundingClientRect().width),
    mainW: Math.round(document.querySelector('.x-main').getBoundingClientRect().width),
    railW: Math.round(document.querySelector('.x-rail').getBoundingClientRect().width),
  }))
  console.log('detailBoot', dSk)
  const dPath = join(MEDIA, 'frontend-cls-fix-detail-boot.png')
  await page2.screenshot({ path: dPath, fullPage: false })
  save('frontend-cls-fix-detail-boot.png', dPath)

  await browser.close()

  const deltas = {
    nav: Math.abs((sk.nav?.w || 0) - (ld.nav?.w || 0)),
    main: Math.abs((sk.main?.w || 0) - (ld.main?.w || 0)),
    rail: Math.abs((sk.rail?.w || 0) - (ld.rail?.w || 0)),
    panelW: Math.abs((sk.panel?.w || 0) - (ld.panel?.w || 0)),
    panelH: Math.abs((sk.panel?.h || 0) - (ld.panel?.h || 0)),
    stripH: Math.abs((sk.strip?.h || 0) - (ld.strip?.h || 0)),
  }
  console.log('deltas', deltas)
  writeFileSync(join(STORE, 'internal', 'frontend-cls-fix-measure.json'), JSON.stringify({ sk, ld, dSk, deltas }, null, 2))

  if (deltas.nav > 1 || deltas.main > 1 || deltas.rail > 1) throw new Error(`column Δ too large ${JSON.stringify(deltas)}`)
  if (deltas.panelW > 2 || deltas.panelH > 2) throw new Error(`panel Δ too large ${JSON.stringify(deltas)}`)
  if (deltas.stripH > 8) throw new Error(`strip height Δ too large ${JSON.stringify(deltas)}`)
  if (ld.headerLabel) throw new Error('duplicate header label present')
  if (dSk.hasHomeListSk) throw new Error('detail boot still shows home list skeleton')
  console.log(JSON.stringify({ ok: true, deltas, widths: { nav: ld.nav?.w, main: ld.main?.w, rail: ld.rail?.w } }))
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})
