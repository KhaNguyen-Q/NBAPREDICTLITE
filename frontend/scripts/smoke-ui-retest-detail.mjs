import { chromium } from 'playwright'

const MEDIA =
  'C:\\Users\\nguye\\AppData\\Local\\Cursor\\AgentStores\\cursor_agent_stores\\bc-40b9adbd-1bd7-4738-81a2-fc0265c60e70\\files\\media'

const browser = await chromium.launch({ headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
await page.goto('http://localhost:5173/', { waitUntil: 'networkidle' })
await page.waitForTimeout(1500)
const href = await page.locator('a[href*="/game/"]').first().getAttribute('href')
console.log('href', href)
await page.locator('a[href*="/game/"]').first().click()
await page.waitForURL(/\/game\//, { timeout: 15000 })
await page.waitForTimeout(3000)
const info = await page.evaluate(() => ({
  url: location.href,
  title: document.title,
  text: document.body.innerText.slice(0, 800),
  h: document.body.scrollHeight,
  errors: [...document.querySelectorAll('.error, .error-banner, [role=alert]')].map((e) =>
    e.textContent.trim()
  ),
  hasProb: !!document.querySelector('.prob-grid, [class*="prob"]'),
}))
console.log(JSON.stringify(info, null, 2))
await page.screenshot({ path: `${MEDIA}\\frontend-ui-retest-game-detail.png`, fullPage: false })
await page.screenshot({ path: `${MEDIA}\\frontend-ui-retest-game-detail-full.png`, fullPage: true })
await browser.close()
