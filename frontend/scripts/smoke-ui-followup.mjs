import { chromium } from 'playwright'
import { join } from 'node:path'

const MEDIA =
  'C:\\Users\\nguye\\AppData\\Local\\Cursor\\AgentStores\\cursor_agent_stores\\bc-40b9adbd-1bd7-4738-81a2-fc0265c60e70\\files\\media'

const gamePayload = await (await fetch('http://127.0.0.1:8000/upcoming-games?limit=1')).json()
const g = gamePayload.games[0]
console.log('GAME', g.game_id, g.home_team_id, g.away_team_id)

// Probe proxy from Node
for (const url of [
  'http://127.0.0.1:5173/api/upcoming-games?limit=1',
  'http://[::1]:5173/api/upcoming-games?limit=1',
]) {
  try {
    const r = await fetch(url, { headers: { Accept: 'application/json' } })
    const text = await r.text()
    console.log('PROBE', url, r.status, text.slice(0, 100).replace(/\n/g, ' '))
  } catch (e) {
    console.log('PROBE_FAIL', url, e.message)
  }
}

const browser = await chromium.launch({ headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
const resps = []
page.on('response', (r) => {
  if (r.url().includes('predict') || r.url().includes('8000') || r.url().includes('/api')) {
    resps.push(`${r.status()} ${r.url()}`)
  }
})

const detailUrl = `http://127.0.0.1:5173/game/${encodeURIComponent(g.game_id)}?home=${g.home_team_id}&away=${g.away_team_id}&model=champion`
await page.goto(detailUrl, { waitUntil: 'domcontentloaded', timeout: 30000 })
await page.waitForTimeout(2500)
await page.screenshot({ path: join(MEDIA, 'frontend-ui-test-detail.png'), fullPage: false })
const title = await page.locator('h1, .matchup, .lede, .eyebrow').allTextContents()
const probs = await page.locator('[aria-label="Win probabilities"], .prob-grid').count()
const err = await page.locator('.status.error, .status').allTextContents()
console.log(JSON.stringify({ url: page.url(), title, probs, err, resps }, null, 2))

// Mobile settled
await page.setViewportSize({ width: 390, height: 844 })
await page.goto('http://127.0.0.1:5173/', { waitUntil: 'domcontentloaded' })
await page.locator('#slate-search').waitFor({ state: 'visible', timeout: 20000 })
await page.waitForTimeout(1000)
await page.screenshot({ path: join(MEDIA, 'frontend-ui-test-mobile.png'), fullPage: false })

const overflow = await page.evaluate(() => ({
  sw: document.documentElement.scrollWidth,
  cw: document.documentElement.clientWidth,
}))
console.log('MOBILE_OVERFLOW', overflow)

const offenders = await page.evaluate(() => {
  const cw = document.documentElement.clientWidth
  return [...document.querySelectorAll('*')]
    .filter((el) => el.getBoundingClientRect().right > cw + 2)
    .slice(0, 15)
    .map((el) => ({
      tag: el.tagName,
      cls: String(el.className || '').slice(0, 90),
      right: Math.round(el.getBoundingClientRect().right),
      w: Math.round(el.getBoundingClientRect().width),
    }))
})
console.log('OFFENDERS', JSON.stringify(offenders, null, 2))

// Footer in dark on mobile
const themeBtn = page.getByRole('button', { name: /Switch to dark mode|Switch to light mode/i }).first()
if (await themeBtn.count()) {
  const label = await themeBtn.getAttribute('aria-label')
  if (label?.includes('dark')) await themeBtn.click()
  await page.waitForTimeout(400)
  await page.locator('.site-footer').scrollIntoViewIfNeeded()
  await page.screenshot({
    path: join(MEDIA, 'frontend-ui-test-mobile-footer-dark.png'),
    fullPage: false,
  })
}

await browser.close()
console.log('DONE')
