/**
 * Home QA layout smoke: staggered skeleton, left standings, no hub banner,
 * how-predictions sheet, Privacy/Terms. Saves screenshots under media/.
 */
import { chromium } from 'playwright'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'

const BASE = process.env.COURTLINE_URL || 'http://127.0.0.1:5173'
const MEDIA =
  process.env.COURTLINE_MEDIA ||
  'C:\\Users\\nguye\\AppData\\Local\\Cursor\\AgentStores\\cursor_agent_stores\\bc-40b9adbd-1bd7-4738-81a2-fc0265c60e70\\files\\media'

mkdirSync(MEDIA, { recursive: true })

const issues = []

function fail(msg) {
  issues.push(msg)
  console.error('FAIL:', msg)
}

async function shot(page, name) {
  const path = join(MEDIA, name)
  await page.screenshot({ path, fullPage: false })
  console.log('shot', path)
  return path
}

async function main() {
  const browser = await chromium.launch({ headless: true })
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    colorScheme: 'light',
  })
  await context.addInitScript(() => {
    try {
      sessionStorage.clear()
      localStorage.removeItem('courtline-boot-seen')
    } catch {
      /* ignore */
    }
  })

  const page = await context.newPage()
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded', timeout: 60000 })

  // Early skeleton (before 2s unlock)
  await page.waitForTimeout(500)
  const earlySkeleton = await page.locator('.sk-live-row, .sk-score-card, [aria-busy="true"]').count()
  if (earlySkeleton < 1) fail('Expected skeleton placeholders before 2s unlock')
  await shot(page, 'frontend-qa-home-skeleton.png')

  const earlyHub = await page.locator('.hub-banner').count()
  if (earlyHub > 0) fail('Hub banner still present during load')

  // Wait past min skeleton + real game rows (not skeleton .live-panel)
  await page.waitForFunction(
    () =>
      document.querySelectorAll('.live-list .live-row').length > 0 ||
      document.querySelector('.live-panel .status') != null,
    { timeout: 25000 },
  )
  await page.waitForTimeout(400)
  await shot(page, 'frontend-qa-home-loaded.png')

  const hub = await page.locator('.hub-banner').count()
  if (hub > 0) fail('Large NBA Hub button/banner still present')

  const leftStandings = await page.locator('.x-nav-standings .standings-widget').count()
  if (leftStandings < 1) fail('Standings missing from left rail')

  const rightStandings = await page.locator('.x-rail .standings-widget').count()
  if (rightStandings > 0) fail('Standings still on right rail')

  const howBtn = page.getByRole('button', { name: /How predictions work/i })
  await howBtn.scrollIntoViewIfNeeded()
  if ((await howBtn.count()) < 1) fail('How predictions work button missing')
  await howBtn.click()
  await page.waitForSelector('.how-predictions', { timeout: 5000 })
  const howText = await page.locator('.how-predictions').innerText()
  if (!/Champion|Baseline|feature/i.test(howText)) fail('How predictions sheet missing readable model/feature copy')
  if (/home_team_id|feature_as_of|win_prob_raw/i.test(howText)) fail('How predictions sheet exposes raw var names')
  await shot(page, 'frontend-qa-home-how-predictions.png')
  await page.keyboard.press('Escape')

  await page.goto(BASE + '/privacy', { waitUntil: 'domcontentloaded', timeout: 30000 })
  await page.waitForSelector('.legal-page h1', { timeout: 10000 })
  const privacy = await page.locator('.legal-page').innerText()
  if (privacy.length < 400) fail('Privacy page copy too thin')
  if (/lorem ipsum|TODO|placeholder/i.test(privacy)) fail('Privacy page has placeholder copy')
  await shot(page, 'frontend-qa-home-privacy.png')

  await page.goto(BASE + '/terms', { waitUntil: 'domcontentloaded', timeout: 30000 })
  await page.waitForSelector('.legal-page h1', { timeout: 10000 })
  const terms = await page.locator('.legal-page').innerText()
  if (terms.length < 400) fail('Terms page copy too thin')
  if (/lorem ipsum|TODO|placeholder/i.test(terms)) fail('Terms page has placeholder copy')
  await shot(page, 'frontend-qa-home-terms.png')

  await browser.close()

  if (issues.length) {
    console.error(JSON.stringify({ ok: false, issues }, null, 2))
    process.exit(1)
  }
  console.log(JSON.stringify({ ok: true, issues: [] }, null, 2))
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})
