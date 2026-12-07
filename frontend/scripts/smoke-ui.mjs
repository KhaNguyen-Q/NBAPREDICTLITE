/**
 * Court Oracle · NBA — interactive UI smoke test (Playwright headless Chromium).
 * Run: node scripts/smoke-ui.mjs
 */
import { chromium } from 'playwright'
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'

const BASE = process.env.COURTLINE_URL || 'http://127.0.0.1:5173'
const MEDIA =
  process.env.COURTLINE_MEDIA ||
  'C:\\Users\\nguye\\AppData\\Local\\Cursor\\AgentStores\\cursor_agent_stores\\bc-40b9adbd-1bd7-4738-81a2-fc0265c60e70\\files\\media'

mkdirSync(MEDIA, { recursive: true })

const issues = []
const notes = []
const flows = []

function issue(severity, title, steps, expected, actual, screenshot) {
  issues.push({ severity, title, steps, expected, actual, screenshot })
}

function note(msg) {
  notes.push(msg)
}

async function shot(page, name) {
  const path = join(MEDIA, name)
  await page.screenshot({ path, fullPage: false })
  return path
}

async function contrastSample(page) {
  return page.evaluate(() => {
    const pick = (sel) => {
      const el = document.querySelector(sel)
      if (!el) return null
      const cs = getComputedStyle(el)
      return {
        sel,
        color: cs.color,
        bg: cs.backgroundColor,
        opacity: cs.opacity,
      }
    }
    const root = document.documentElement
    return {
      theme: root.getAttribute('data-theme') || root.className || (root.classList.contains('dark') ? 'dark' : 'unknown'),
      darkClass: root.classList.contains('dark'),
      bodyBg: getComputedStyle(document.body).backgroundColor,
      footer: pick('.site-footer'),
      footerName: pick('.site-footer-name'),
      footerLegal: pick('.site-footer-legal'),
      brand: pick('.x-brand-text, .shell-header-label'),
      search: pick('.search-input'),
    }
  })
}

async function overflowCheck(page) {
  return page.evaluate(() => {
    const doc = document.documentElement
    return {
      scrollWidth: doc.scrollWidth,
      clientWidth: doc.clientWidth,
      overflowX: doc.scrollWidth > doc.clientWidth + 2,
    }
  })
}

async function main() {
  const browser = await chromium.launch({ headless: true })
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    colorScheme: 'light',
  })
  // Fresh session — force boot skeleton
  await context.addInitScript(() => {
    try {
      sessionStorage.removeItem('courtline-boot-seen')
    } catch {
      /* ignore */
    }
  })

  const page = await context.newPage()
  const consoleErrors = []
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text())
  })
  page.on('pageerror', (err) => consoleErrors.push(String(err)))

  // —— 1. Boot / skeleton ——
  flows.push('Boot skeleton on first load (sessionStorage cleared)')
  const t0 = Date.now()
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded', timeout: 30000 })

  const skeletonVisible = await page
    .locator('[aria-label="Loading"], .page-skeleton')
    .first()
    .isVisible()
    .catch(() => false)

  let skeletonDurationMs = 0
  if (skeletonVisible) {
    const skStart = Date.now() - (Date.now() - t0)
    await page
      .locator('[aria-label="Loading"], .page-skeleton')
      .first()
      .waitFor({ state: 'hidden', timeout: 15000 })
      .catch(() => {})
    skeletonDurationMs = Date.now() - skStart
    // Prefer measuring from navigation
    skeletonDurationMs = Date.now() - t0
  } else {
    // Maybe already past — wait briefly and check boot key
    await page.waitForTimeout(200)
    const bootKey = await page.evaluate(() => sessionStorage.getItem('courtline-boot-seen'))
    if (!bootKey) {
      // Wait for content or skeleton
      const appeared = await page
        .locator('[aria-label="Loading"], .page-skeleton, #slate-search, .live-list')
        .first()
        .waitFor({ state: 'visible', timeout: 5000 })
        .then(() => true)
        .catch(() => false)
      const stillSkeleton = await page
        .locator('[aria-label="Loading"], .page-skeleton')
        .first()
        .isVisible()
        .catch(() => false)
      if (stillSkeleton) {
        await page
          .locator('[aria-label="Loading"], .page-skeleton')
          .first()
          .waitFor({ state: 'hidden', timeout: 15000 })
        skeletonDurationMs = Date.now() - t0
      } else if (!appeared) {
        issue(
          'Major',
          'Boot skeleton never appeared and home content missing',
          ['Clear sessionStorage courtline-boot-seen', 'Load /'],
          '≥1s skeleton then home',
          'Neither skeleton nor home content within timeout',
        )
      } else {
        note('Boot skeleton not observed (content already visible); duration not measured')
      }
    } else {
      note('Boot key already set before observation; skeleton may have completed too fast to catch')
      skeletonDurationMs = Date.now() - t0
    }
  }

  if (skeletonDurationMs > 0 && skeletonDurationMs < 900) {
    issue(
      'Major',
      'Boot skeleton shorter than expected ≥1s',
      ['Fresh session (no courtline-boot-seen)', 'Load /'],
      'Skeleton visible ≥1000ms',
      `Observed ~${skeletonDurationMs}ms until content ready`,
    )
  } else if (skeletonDurationMs >= 900) {
    note(`Boot skeleton held ~${skeletonDurationMs}ms (≥1s OK)`)
  }

  // Wait for home content
  await page.locator('#slate-search, .search-input').first().waitFor({ state: 'visible', timeout: 20000 })
  await page.waitForTimeout(400)

  const bootKeyAfter = await page.evaluate(() => sessionStorage.getItem('courtline-boot-seen'))
  if (bootKeyAfter !== '1') {
    issue(
      'Minor',
      'sessionStorage courtline-boot-seen not set to 1 after boot',
      ['Complete first load'],
      'courtline-boot-seen === "1"',
      `Got ${JSON.stringify(bootKeyAfter)}`,
    )
  }

  const homeShot = await shot(page, 'frontend-ui-test-home.png')
  flows.push('Home desktop light (~1440px) — search, pills, list')

  // —— Search ——
  const search = page.locator('#slate-search')
  await search.fill('Lakers')
  await page.waitForTimeout(300)
  const afterSearch = await page.locator('.live-list .live-row').count()
  const emptyStatus = await page.locator('.live-panel .status').first().textContent().catch(() => '')
  note(`Search "Lakers": ${afterSearch} rows; status="${(emptyStatus || '').trim()}"`)
  await search.fill('')
  await page.waitForTimeout(200)

  // —— Schedule / Today pills ——
  const schedulePill = page.getByRole('tablist', { name: 'NBA views' }).getByRole('button', { name: /Schedule/i })
  const todayPill = page.getByRole('tablist', { name: 'NBA views' }).getByRole('button', { name: /Today/i })
  await todayPill.click()
  await page.waitForTimeout(300)
  const todayHeading = await page.locator('.live-panel-head h2').textContent()
  if (!/Today/i.test(todayHeading || '')) {
    issue(
      'Major',
      'Today pill did not switch panel heading',
      ['Click Today pill'],
      'Heading "Today"',
      `Got "${todayHeading}"`,
    )
  }
  await schedulePill.click()
  await page.waitForTimeout(300)
  const schedHeading = await page.locator('.live-panel-head h2').textContent()
  if (!/Upcoming/i.test(schedHeading || '')) {
    issue(
      'Minor',
      'Schedule pill heading unexpected',
      ['Click Schedule pill'],
      'Heading "Upcoming"',
      `Got "${schedHeading}"`,
    )
  }

  // —— Rails: Standings / Top Predictions / Latest News ——
  flows.push('Rails: Standings East/West/All, Top Predictions Players/Games, Latest News')
  const standings = page.getByRole('region', { name: 'NBA Standings' }).or(page.locator('[aria-label="NBA Standings"]'))
  if ((await standings.count()) === 0) {
    issue('Critical', 'Standings widget missing', ['Load Home'], 'NBA Standings region', 'Not found')
  } else {
    for (const conf of ['West', 'All', 'East']) {
      await standings.getByRole('tab', { name: conf, exact: true }).click()
      await page.waitForTimeout(150)
      const selected = await standings.getByRole('tab', { name: conf, exact: true }).getAttribute('aria-selected')
      if (selected !== 'true') {
        issue(
          'Major',
          `Standings ${conf} tab not selected`,
          [`Click Standings ${conf}`],
          'aria-selected=true',
          `aria-selected=${selected}`,
        )
      }
    }
  }

  const preds = page.locator('[aria-label="Top Predictions"]')
  if ((await preds.count()) === 0) {
    issue('Major', 'Top Predictions widget missing', ['Load Home'], 'Top Predictions region', 'Not found')
  } else {
    await preds.getByRole('tab', { name: 'Games' }).click()
    await page.waitForTimeout(200)
    await preds.getByRole('tab', { name: 'Players' }).click()
    await page.waitForTimeout(200)
  }

  const news = page.locator('[aria-label="Latest News"]')
  if ((await news.count()) === 0) {
    issue('Major', 'Latest News widget missing', ['Load Home'], 'Latest News region', 'Not found')
  } else {
    const more = news.getByRole('link', { name: /More NBA news/i })
    if ((await more.count()) === 0) {
      issue('Minor', 'Latest News "more" link missing', ['Inspect news widget head'], 'aria-label More NBA news', 'Not found')
    } else {
      const href = await more.getAttribute('href')
      if (!href || !/nba\.com/i.test(href)) {
        issue('Minor', 'Latest News more link unexpected href', ['Inspect more link'], 'nba.com/news', `href=${href}`)
      }
    }
  }

  // —— Open game row → GameDetail ——
  flows.push('Open game row → GameDetail')
  const rowCount = await page.locator('.live-list .live-row').count()
  if (rowCount === 0) {
    issue(
      'Critical',
      'No game rows to open',
      ['Load Home with Schedule view'],
      'At least one .live-row',
      '0 rows — API empty or filter mismatch',
    )
  } else {
    await page.locator('.live-list .live-row').first().click()
    await page.waitForURL(/\/game\//, { timeout: 15000 }).catch(() => {})
    const url = page.url()
    if (!/\/game\//.test(url)) {
      issue('Critical', 'Game row click did not navigate to GameDetail', ['Click first live-row'], '/game/:id', url)
    } else {
      await page.waitForTimeout(800)
      const detailHasContent =
        (await page.locator('[aria-label="Win probabilities"], .prob-grid, .lede, .eyebrow').count()) > 0
      if (!detailHasContent) {
        issue(
          'Major',
          'GameDetail missing expected sections',
          ['Open a game'],
          'Win probabilities / lede / eyebrow',
          'None found',
        )
      }
      const detailShot = await shot(page, 'frontend-ui-test-detail.png')
      note(`Detail screenshot: ${detailShot}`)
    }
  }

  // Back home for theme / footer
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
  // boot already seen — no long skeleton
  await page.locator('#slate-search').waitFor({ state: 'visible', timeout: 15000 })
  await page.waitForTimeout(300)

  // —— Theme toggle ——
  flows.push('Theme toggler light ↔ dark; contrast/footer')
  const lightContrast = await contrastSample(page)
  const themeBtn = page.getByRole('button', { name: /Switch to dark mode|Switch to light mode/i }).first()
  if ((await themeBtn.count()) === 0) {
    issue('Critical', 'Theme toggler missing', ['Home header'], 'Theme button', 'Not found')
  } else {
    const beforeLabel = await themeBtn.getAttribute('aria-label')
    await themeBtn.click()
    await page.waitForTimeout(500)
    const afterLabel = await themeBtn.getAttribute('aria-label')
    const darkContrast = await contrastSample(page)
    const darkShot = await shot(page, 'frontend-ui-test-dark.png')
    note(`Theme: "${beforeLabel}" → "${afterLabel}"; shot ${darkShot}`)
    note(`Light contrast sample: ${JSON.stringify(lightContrast)}`)
    note(`Dark contrast sample: ${JSON.stringify(darkContrast)}`)

    if (beforeLabel === afterLabel) {
      issue(
        'Major',
        'Theme toggle aria-label did not change',
        ['Click theme toggler'],
        'Label flips light↔dark',
        `Still "${afterLabel}"`,
      )
    }

    // Footer blend check in dark
    await page.locator('.site-footer').scrollIntoViewIfNeeded()
    await page.waitForTimeout(200)
    const footerStyles = await page.evaluate(() => {
      const footer = document.querySelector('.site-footer')
      const frame = document.querySelector('.app-frame') || document.body
      if (!footer) return null
      const f = getComputedStyle(footer)
      const b = getComputedStyle(frame)
      return {
        footerBg: f.backgroundColor,
        footerColor: f.color,
        frameBg: b.backgroundColor,
        borderTop: f.borderTopColor,
      }
    })
    note(`Dark footer styles: ${JSON.stringify(footerStyles)}`)

    // Toggle back to light
    await themeBtn.click()
    await page.waitForTimeout(400)
  }

  // —— Footer scroll ——
  flows.push('Scroll to footer')
  await page.locator('.site-footer').scrollIntoViewIfNeeded()
  const footerVisible = await page.locator('.site-footer').isVisible()
  if (!footerVisible) {
    issue('Major', 'Footer not visible after scroll', ['Scroll to .site-footer'], 'Visible', 'Hidden')
  }
  const footerName = await page.locator('.site-footer-name').textContent().catch(() => '')
  note(`Footer brand: "${(footerName || '').trim()}"`)

  const deskOverflow = await overflowCheck(page)
  if (deskOverflow.overflowX) {
    issue(
      'Major',
      'Horizontal overflow at desktop 1440',
      ['Viewport 1440x900', 'Scroll/measure document'],
      'No overflow-x',
      `scrollWidth=${deskOverflow.scrollWidth} clientWidth=${deskOverflow.clientWidth}`,
    )
  }

  // —— Mobile 390 ——
  flows.push('Mobile viewport ~390px')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
  await page.locator('#slate-search, .feed, .page-skeleton').first().waitFor({ state: 'visible', timeout: 15000 })
  await page.waitForTimeout(600)
  const mobileShot = await shot(page, 'frontend-ui-test-mobile.png')
  note(`Mobile screenshot: ${mobileShot}`)
  const mobOverflow = await overflowCheck(page)
  if (mobOverflow.overflowX) {
    issue(
      'Major',
      'Horizontal overflow at mobile 390',
      ['Viewport 390x844'],
      'No overflow-x',
      `scrollWidth=${mobOverflow.scrollWidth} clientWidth=${mobOverflow.clientWidth}`,
    )
  }

  // Nav / a11y spot checks
  flows.push('A11y spot-check (names, focus)')
  const unnamedButtons = await page.evaluate(() => {
    const btns = [...document.querySelectorAll('button')]
    return btns
      .filter((b) => {
        const name =
          b.getAttribute('aria-label') ||
          b.getAttribute('title') ||
          (b.textContent || '').trim()
        return !name
      })
      .slice(0, 5)
      .map((b) => b.className)
  })
  if (unnamedButtons.length) {
    issue(
      'Minor',
      'Buttons without accessible name',
      ['Inspect all buttons'],
      'Every button has name',
      `Classes: ${unnamedButtons.join(' | ')}`,
    )
  }

  // Focus visible on theme toggle after tab — soft check
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
  await page.locator('#slate-search').waitFor({ state: 'visible', timeout: 15000 })
  await page.keyboard.press('Tab')
  await page.keyboard.press('Tab')
  await page.keyboard.press('Tab')
  const focusInfo = await page.evaluate(() => {
    const el = document.activeElement
    if (!el) return null
    const cs = getComputedStyle(el)
    return {
      tag: el.tagName,
      name: el.getAttribute('aria-label') || (el.textContent || '').trim().slice(0, 40),
      outline: cs.outline,
      outlineWidth: cs.outlineWidth,
      boxShadow: cs.boxShadow,
    }
  })
  note(`Focus after Tab×3: ${JSON.stringify(focusInfo)}`)

  if (consoleErrors.length) {
    const unique = [...new Set(consoleErrors)].slice(0, 8)
    issue(
      'Minor',
      'Console errors during smoke',
      ['Browse home + detail + theme'],
      'No page errors',
      unique.join(' || '),
    )
  }

  await browser.close()

  const summary = {
    verdict:
      issues.some((i) => i.severity === 'Critical')
        ? 'Fail'
        : issues.some((i) => i.severity === 'Major')
          ? 'Pass with notes'
          : issues.length
            ? 'Pass with notes'
            : 'Pass',
    base: BASE,
    playwright: '1.65.1',
    viewports: ['1440x900', '390x844'],
    themes: ['light', 'dark'],
    flows,
    issues,
    notes,
    screenshots: [
      join(MEDIA, 'frontend-ui-test-home.png'),
      join(MEDIA, 'frontend-ui-test-detail.png'),
      join(MEDIA, 'frontend-ui-test-dark.png'),
      join(MEDIA, 'frontend-ui-test-mobile.png'),
    ],
    homeShot,
  }

  const outPath = join(dirname(MEDIA), 'internal', 'smoke-ui-raw.json')
  try {
    mkdirSync(dirname(outPath), { recursive: true })
    writeFileSync(outPath, JSON.stringify(summary, null, 2))
  } catch {
    writeFileSync(join(process.cwd(), 'smoke-ui-raw.json'), JSON.stringify(summary, null, 2))
  }

  console.log(JSON.stringify(summary, null, 2))
  process.exit(summary.verdict === 'Fail' ? 1 : 0)
}

main().catch((err) => {
  console.error('SMOKE_FATAL', err)
  process.exit(2)
})
