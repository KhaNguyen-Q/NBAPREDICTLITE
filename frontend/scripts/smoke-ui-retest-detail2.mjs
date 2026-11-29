import { chromium } from 'playwright'

const MEDIA =
  'C:\\Users\\nguye\\AppData\\Local\\Cursor\\AgentStores\\cursor_agent_stores\\bc-40b9adbd-1bd7-4738-81a2-fc0265c60e70\\files\\media'

const browser = await chromium.launch({ headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
const consoleLogs = []
const pageErrors = []
page.on('console', (m) => consoleLogs.push({ type: m.type(), text: m.text() }))
page.on('pageerror', (e) => pageErrors.push(String(e)))

await page.goto(
  'http://localhost:5173/game/22600304?home=1610612762&away=1610612756&model=champion',
  { waitUntil: 'domcontentloaded' }
)
await page.waitForTimeout(4000)

const info = await page.evaluate(() => ({
  url: location.href,
  rootHTML: document.querySelector('#root')?.innerHTML?.slice(0, 1500) || null,
  bodyHTML: document.body?.innerHTML?.slice(0, 1500) || null,
  childCount: document.body?.childElementCount,
  ready: document.readyState,
}))
console.log(JSON.stringify({ info, pageErrors, consoleLogs: consoleLogs.slice(0, 40) }, null, 2))
await page.screenshot({ path: `${MEDIA}\\frontend-ui-retest-game-detail.png`, fullPage: false })
await browser.close()
