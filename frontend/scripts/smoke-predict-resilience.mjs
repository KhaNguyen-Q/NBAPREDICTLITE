/**
 * Game page resilience smoke (audit C1): the page must never sit on skeletons forever.
 *
 *  1. happy path against the real API: probabilities, then player projections
 *  2. projections request hangs: probabilities stay up, projections show an error + Retry
 *  3. probability request hangs: page shows an error + Retry instead of skeletons
 *
 * Needs the Vite dev server (npm run dev) and the API on 127.0.0.1:8000.
 * Usage: COURTLINE_GAME=/game/<id>?home=<id>&away=<id> node scripts/smoke-predict-resilience.mjs
 */
import { chromium } from 'playwright'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'

const BASE = process.env.COURTLINE_URL || 'http://127.0.0.1:5173'
const GAME = process.env.COURTLINE_GAME || '/game/0022601205?home=1610612745&away=1610612756'
const MEDIA = process.env.COURTLINE_MEDIA || join(process.cwd(), 'qa-media')
mkdirSync(MEDIA, { recursive: true })

const failures = []
const check = (ok, msg) => {
  console.log(`${ok ? 'PASS' : 'FAIL'}: ${msg}`)
  if (!ok) failures.push(msg)
}

async function hangPredict(page, { projections }) {
  await page.route('**/predict/team', async (route) => {
    const body = JSON.parse(route.request().postData() || '{}')
    if (Boolean(body.include_player_projection) === projections) {
      return // never fulfil: simulates the production hang
    }
    return route.continue()
  })
}

async function run(name, setup, assertions) {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  await page.addInitScript(() => sessionStorage.setItem('courtline-boot-seen', '1'))
  if (setup) await setup(page)
  const started = Date.now()
  await page.goto(`${BASE}${GAME}`)
  try {
    await assertions(page, started)
  } catch (err) {
    check(false, `${name}: ${err.message.split('\n')[0]}`)
  }
  await page.screenshot({ path: join(MEDIA, `predict-${name}.png`) })
  await browser.close()
}

await run('happy', null, async (page, started) => {
  await page.getByText(/Home win ·/).waitFor({ timeout: 20_000 })
  check(true, `happy: probabilities visible after ${Date.now() - started} ms`)
  await page.locator('.boxscore-table').first().waitFor({ timeout: 35_000 })
  check(true, `happy: player projection table visible after ${Date.now() - started} ms`)
})

await run('projections-hang', (page) => hangPredict(page, { projections: true }), async (page, started) => {
  await page.getByText(/Home win ·/).waitFor({ timeout: 20_000 })
  check(true, `projections-hang: probabilities visible after ${Date.now() - started} ms`)
  await page.getByText('Loading player projections…').waitFor({ timeout: 5_000 })
  check(true, 'projections-hang: loading notice shown')
  await page.getByText(/took longer than 30s/).waitFor({ timeout: 40_000 })
  check(true, `projections-hang: timeout message after ${Date.now() - started} ms`)
  check(await page.getByRole('button', { name: 'Retry' }).isVisible(), 'projections-hang: Retry button visible')
  check(await page.getByText(/Home win ·/).isVisible(), 'projections-hang: probabilities still visible')
})

await run('probability-hang', (page) => hangPredict(page, { projections: false }), async (page, started) => {
  await page.getByText(/took longer than 15s/).waitFor({ timeout: 25_000 })
  check(true, `probability-hang: timeout error after ${Date.now() - started} ms`)
  const retry = page.getByRole('button', { name: 'Retry' })
  check(await retry.isVisible(), 'probability-hang: Retry button visible')
  check((await page.locator('.skeleton, [class*="skeleton"]').count()) === 0, 'probability-hang: no skeletons left')
  await page.unroute('**/predict/team')
  await retry.click()
  await page.getByText(/Home win ·/).waitFor({ timeout: 20_000 })
  check(true, 'probability-hang: Retry recovers once the API answers')
})

console.log(failures.length ? `\n${failures.length} failure(s)` : '\nall checks passed')
process.exit(failures.length ? 1 : 0)
