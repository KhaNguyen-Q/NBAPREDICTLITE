/**
 * Re-smoke against the healthy Vite (localhost / ::1) where /api proxy works.
 */
import { chromium } from 'playwright'
import { join } from 'node:path'
import { writeFileSync } from 'node:fs'

const MEDIA =
  'C:\\Users\\nguye\\AppData\\Local\\Cursor\\AgentStores\\cursor_agent_stores\\bc-40b9adbd-1bd7-4738-81a2-fc0265c60e70\\files\\media'
const BASE = process.env.COURTLINE_URL || 'http://localhost:5173'

const issues = []
const notes = []
const flows = []

function issue(severity, title, steps, expected, actual, screenshot) {
  issues.push({ severity, title, steps, expected, actual, screenshot })
}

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

flows.push('Boot skeleton')
const t0 = Date.now()
await page.goto(BASE + '/', { waitUntil: 'domcontentloaded', timeout: 30000 })

// Probe API from page origin after navigation
const probe = await page.evaluate(async () => {
  const r = await fetch(`/api/upcoming-games?limit=1`, {
    headers: { Accept: 'application/json' },
  })
  const t = await r.text()
  return { status: r.status, head: t.slice(0, 80), href: location.href }
})
notes.push(`API probe via page: ${JSON.stringify(probe)}`)
const sk = page.locator('[aria-label="Loading"], .page-skeleton').first()
const skSeen = await sk.isVisible().catch(() => false)
if (skSeen) {
  await sk.waitFor({ state: 'hidden', timeout: 15000 })
  notes.push(`Boot skeleton ~${Date.now() - t0}ms`)
} else {
  await page.locator('#slate-search').waitFor({ state: 'visible', timeout: 20000 })
  notes.push(`Boot skeleton not observed; content ready ~${Date.now() - t0}ms`)
}
await page.locator('#slate-search').waitFor({ state: 'visible', timeout: 20000 })
await page.waitForTimeout(400)
await page.screenshot({ path: join(MEDIA, 'frontend-ui-test-home.png'), fullPage: false })
flows.push('Home desktop light')

const rowCount = await page.locator('.live-list .live-row').count()
const statusText = (await page.locator('.live-panel .status').allTextContents()).join(' | ')
notes.push(`Rows=${rowCount}; status="${statusText}"`)

// Search
await page.locator('#slate-search').fill('Suns')
await page.waitForTimeout(250)
const suns = await page.locator('.live-list .live-row').count()
notes.push(`Search Suns rows=${suns}`)
await page.locator('#slate-search').fill('')

// Pills
await page.getByRole('tablist', { name: 'NBA views' }).getByRole('button', { name: /Today/i }).click()
await page.waitForTimeout(200)
notes.push(`Today h2=${await page.locator('.live-panel-head h2').textContent()}`)
await page.getByRole('tablist', { name: 'NBA views' }).getByRole('button', { name: /Schedule/i }).click()
await page.waitForTimeout(200)

// Rails
flows.push('Rails standings/predictions/news')
const standings = page.locator('[aria-label="NBA Standings"]')
for (const conf of ['West', 'All', 'East']) {
  await standings.getByRole('tab', { name: conf, exact: true }).click()
  await page.waitForTimeout(100)
}
const preds = page.locator('[aria-label="Top Predictions"]')
await preds.getByRole('tab', { name: 'Games' }).click()
await page.waitForTimeout(150)
await preds.getByRole('tab', { name: 'Players' }).click()
const newsMore = page.locator('[aria-label="Latest News"]').getByRole('link', { name: /More NBA news/i })
notes.push(`News more href=${await newsMore.getAttribute('href')}`)

// Open game
flows.push('Open game → detail')
if (rowCount === 0) {
  issue(
    'Critical',
    'No game rows on localhost slate',
    [`Open ${BASE}`],
    '≥1 live-row',
    `0 rows; ${statusText}`,
  )
} else {
  await page.locator('.live-list .live-row').first().click()
  await page.waitForURL(/\/game\//, { timeout: 15000 })
  await page.waitForTimeout(1500)
  await page.screenshot({ path: join(MEDIA, 'frontend-ui-test-detail.png'), fullPage: false })
  const probs = await page.locator('[aria-label="Win probabilities"], .prob-grid').count()
  const detailErr = (await page.locator('.status.error, .status').allTextContents()).join(' | ')
  notes.push(`Detail probs=${probs} err="${detailErr}" url=${page.url()}`)
  if (!probs) {
    issue(
      'Major',
      'GameDetail missing win probabilities',
      ['Click first game row'],
      'Win probabilities section',
      detailErr || 'section missing',
    )
  }
}

// Theme + footer
flows.push('Theme dark/light + footer')
await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
await page.locator('#slate-search').waitFor({ state: 'visible', timeout: 15000 })
const themeBtn = page.getByRole('button', { name: /Switch to dark mode|Switch to light mode/i }).first()
await themeBtn.click()
await page.waitForTimeout(500)
await page.screenshot({ path: join(MEDIA, 'frontend-ui-test-dark.png'), fullPage: false })
await page.locator('.site-footer').scrollIntoViewIfNeeded()
const footerBlend = await page.evaluate(() => {
  const f = getComputedStyle(document.querySelector('.site-footer'))
  const frame = getComputedStyle(document.querySelector('.app-frame') || document.body)
  return { footerBg: f.backgroundColor, footerColor: f.color, frameBg: frame.backgroundColor }
})
notes.push(`Dark footer blend: ${JSON.stringify(footerBlend)}`)
await themeBtn.click()
await page.waitForTimeout(300)

// Mobile
flows.push('Mobile 390')
await page.setViewportSize({ width: 390, height: 844 })
await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
await page.locator('#slate-search').waitFor({ state: 'visible', timeout: 20000 })
await page.waitForTimeout(800)
await page.screenshot({ path: join(MEDIA, 'frontend-ui-test-mobile.png'), fullPage: false })
const overflow = await page.evaluate(() => ({
  sw: document.documentElement.scrollWidth,
  cw: document.documentElement.clientWidth,
}))
notes.push(`Mobile overflow ${JSON.stringify(overflow)}`)
if (overflow.sw > overflow.cw + 2) {
  issue('Major', 'Horizontal overflow at 390', ['Viewport 390'], 'No overflow', JSON.stringify(overflow))
}

// Also document 127.0.0.1 proxy failure (dual Vite)
flows.push('Confirm 127.0.0.1 proxy broken (dual Vite)')
const bad = await fetch('http://127.0.0.1:5173/api/upcoming-games?limit=1', {
  headers: { Accept: 'application/json' },
}).then(async (r) => ({ status: r.status, head: (await r.text()).slice(0, 60) }))
const good = await fetch('http://[::1]:5173/api/upcoming-games?limit=1', {
  headers: { Accept: 'application/json' },
}).then(async (r) => ({ status: r.status, head: (await r.text()).slice(0, 60) }))
notes.push(`127.0.0.1 proxy=${JSON.stringify(bad)}; [::1] proxy=${JSON.stringify(good)}`)
if (bad.status !== 200 && good.status === 200) {
  issue(
    'Critical',
    'Dual Vite: 127.0.0.1:5173 /api proxy 404 while [::1]:5173 works',
    [
      'Two Vite processes bind 5173 (IPv4 127.0.0.1 vs IPv6 ::1)',
      'Open http://127.0.0.1:5173/ with VITE_API_URL=/api',
      'GET /api/upcoming-games',
    ],
    'Proxy rewrites to FastAPI /upcoming-games → 200',
    `127.0.0.1 → ${bad.status}; [::1]/localhost) → ${good.status}`,
  )
}

await browser.close()

const summary = {
  verdict: issues.some((i) => i.severity === 'Critical')
    ? 'Fail'
    : issues.length
      ? 'Pass with notes'
      : 'Pass',
  base: BASE,
  flows,
  issues,
  notes,
  screenshots: [
    join(MEDIA, 'frontend-ui-test-home.png'),
    join(MEDIA, 'frontend-ui-test-detail.png'),
    join(MEDIA, 'frontend-ui-test-dark.png'),
    join(MEDIA, 'frontend-ui-test-mobile.png'),
  ],
}
writeFileSync(join(MEDIA, '..', 'internal', 'smoke-ui-localhost.json'), JSON.stringify(summary, null, 2))
console.log(JSON.stringify(summary, null, 2))
