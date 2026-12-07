/**
 * Full-site Court Oracle Playwright QA (PR #10 / home QA branch).
 * Writes screenshots to store media as frontend-full-qa-*.png and JSON summary.
 */
import { chromium } from 'playwright'
import { mkdirSync, writeFileSync, copyFileSync } from 'node:fs'
import { dirname, join } from 'node:path'

const BASE = process.env.COURTLINE_URL || 'http://127.0.0.1:5173'
const API = process.env.COURTLINE_API || 'http://127.0.0.1:8000'
const STORE =
  process.env.COURTLINE_STORE ||
  'C:\\Users\\nguye\\AppData\\Local\\Cursor\\AgentStores\\cursor_agent_stores\\bc-40b9adbd-1bd7-4738-81a2-fc0265c60e70\\files'
const MEDIA = join(STORE, 'media')
const SELF_MEDIA = join(STORE, 'artifacts', 'cursor', 'stores', 'self', 'media')
const DOCS = join(STORE, 'docs')
const SELF_DOCS = join(STORE, 'artifacts', 'cursor', 'stores', 'self', 'docs')

for (const d of [MEDIA, SELF_MEDIA, DOCS, SELF_DOCS]) mkdirSync(d, { recursive: true })

/** @type {Array<{area:string,status:'Pass'|'Fail'|'Blocked',severity?:'Critical'|'Major'|'Minor'|null,notes:string}>} */
const results = []
const shots = []
const blockers = []

function record(area, status, notes, severity = null) {
  results.push({ area, status, severity, notes })
  if (status === 'Fail' || status === 'Blocked') {
    if (severity === 'Critical' || severity === 'Major' || status === 'Blocked') {
      blockers.push({ area, status, severity, notes })
    }
  }
  console.log(`[${status}] ${area}${severity ? ` (${severity})` : ''} — ${notes}`)
}

async function shot(page, name) {
  const file = `frontend-full-qa-${name}.png`
  const path = join(MEDIA, file)
  await page.screenshot({ path, fullPage: false })
  try {
    copyFileSync(path, join(SELF_MEDIA, file))
  } catch {
    /* ignore */
  }
  shots.push(file)
  return path
}

async function apiJson(path) {
  const res = await fetch(`${API}${path}`)
  if (!res.ok) throw new Error(`${path} → ${res.status}`)
  return res.json()
}

async function main() {
  const browser = await chromium.launch({ headless: true })
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    colorScheme: 'light',
  })
  await context.addInitScript(() => {
    try {
      sessionStorage.removeItem('courtline-boot-seen')
      localStorage.removeItem('courtline-boot-seen')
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

  // —— Home: staggered skeleton ≥2s ——
  const t0 = Date.now()
  await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded', timeout: 60000 })
  await page.waitForTimeout(450)
  const earlySk =
    (await page.locator('.sk-live-row, .sk-score-card, .page-skeleton, [aria-busy="true"]').count()) > 0
  await shot(page, 'home-skeleton')
  if (!earlySk) {
    record('Home · skeleton ≥2s staggered', 'Fail', 'No skeleton placeholders observed within ~450ms of load', 'Major')
  } else {
    const stripReadyAt = await page
      .waitForFunction(() => {
        const strip = document.querySelector('#score-strip, .score-strip-wrap.reveal-in')
        const skStrip = document.querySelector('.sk-score-card')
        return Boolean(strip && !skStrip)
      }, { timeout: 20000 })
      .then(() => Date.now() - t0)
      .catch(() => null)
    const listReadyAt = await page
      .waitForFunction(() => document.querySelectorAll('.live-list .live-row').length > 0, {
        timeout: 25000,
      })
      .then(() => Date.now() - t0)
      .catch(() => null)

    if (stripReadyAt == null || listReadyAt == null) {
      record(
        'Home · skeleton ≥2s staggered',
        'Fail',
        `Unlock incomplete: stripMs=${stripReadyAt} listMs=${listReadyAt}`,
        'Critical',
      )
    } else if (Math.min(stripReadyAt, listReadyAt) < 1800) {
      record(
        'Home · skeleton ≥2s staggered',
        'Fail',
        `Content unlocked before ~2s (strip=${stripReadyAt}ms, list=${listReadyAt}ms)`,
        'Major',
      )
    } else {
      const staggered = Math.abs(stripReadyAt - listReadyAt) > 80
      record(
        'Home · skeleton ≥2s staggered',
        'Pass',
        `Strip ${stripReadyAt}ms, list ${listReadyAt}ms${staggered ? ' (independent timing)' : ' (near-simultaneous after min wait)'}`,
      )
    }
  }

  await page.waitForSelector('#slate-search', { timeout: 20000 })
  await page.waitForTimeout(300)
  await shot(page, 'home-loaded')

  // —— No Hub ——
  const hub = await page.locator('.hub-banner').count()
  record(
    'Home · no NBA Hub banner',
    hub === 0 ? 'Pass' : 'Fail',
    hub === 0 ? 'No .hub-banner' : 'Hub banner still present',
    hub === 0 ? null : 'Major',
  )

  // —— Standings left ——
  const leftStand = await page.locator('.x-nav-standings .standings-widget').count()
  const rightStand = await page.locator('.x-rail .standings-widget').count()
  if (leftStand < 1) {
    record('Home · standings left rail', 'Fail', 'Standings missing from .x-nav-standings', 'Critical')
  } else if (rightStand > 0) {
    record('Home · standings left rail', 'Fail', 'Standings still on right rail', 'Major')
  } else {
    const stand = page.locator('.x-nav-standings .standings-widget')
    await stand.getByRole('tab', { name: 'West', exact: true }).click()
    await page.waitForTimeout(150)
    await stand.getByRole('tab', { name: 'All', exact: true }).click()
    await page.waitForTimeout(150)
    await stand.getByRole('tab', { name: 'East', exact: true }).click()
    const rows = await stand.locator('.standings-table tbody tr').count()
    await shot(page, 'standings-left')
    record(
      'Home · standings left rail',
      rows > 0 ? 'Pass' : 'Fail',
      rows > 0 ? `East/West/All tabs work; ${rows} rows` : 'Tabs clicked but table empty',
      rows > 0 ? null : 'Major',
    )
  }

  // —— Search ——
  const search = page.locator('#slate-search')
  const before = await page.locator('.live-list .live-row').count()
  await search.fill('zzz-no-match-xyz')
  await page.waitForTimeout(250)
  const mid = await page.locator('.live-list .live-row').count()
  const emptyMsg = ((await page.locator('.live-panel .status').first().textContent().catch(() => '')) || '').trim()
  await search.fill('ORL')
  await page.waitForTimeout(250)
  const orl = await page.locator('.live-list .live-row').count()
  await search.fill('')
  await page.waitForTimeout(200)
  const after = await page.locator('.live-list .live-row').count()
  const searchOk = mid === 0 && /No games match/i.test(emptyMsg) && orl >= 1 && after === before
  record(
    'Home · search',
    searchOk ? 'Pass' : 'Fail',
    `before=${before} noMatch=${mid} status="${emptyMsg}" orl=${orl} cleared=${after}`,
    searchOk ? null : 'Major',
  )
  await shot(page, 'search')

  // —— Schedule / Today ——
  const todayPill = page.getByRole('tablist', { name: 'NBA views' }).getByRole('button', { name: /Today/i })
  const schedulePill = page.getByRole('tablist', { name: 'NBA views' }).getByRole('button', { name: /Schedule/i })
  await todayPill.click()
  await page.waitForTimeout(250)
  const todayH = ((await page.locator('.live-panel-head h2').textContent()) || '').trim()
  await schedulePill.click()
  await page.waitForTimeout(250)
  const schedH = ((await page.locator('.live-panel-head h2').textContent()) || '').trim()
  const pillsOk = /Today/i.test(todayH) && /Upcoming/i.test(schedH)
  record(
    'Home · Schedule / Today pills',
    pillsOk ? 'Pass' : 'Fail',
    `Today→"${todayH}", Schedule→"${schedH}"`,
    pillsOk ? null : 'Major',
  )
  await shot(page, 'schedule-today')

  // —— Live / score strip ——
  const stripCards = await page.locator('#score-strip .score-card, .score-strip .score-card').count()
  const stripEmpty = await page.locator('#score-strip .status, .score-strip-wrap .status').count()
  if (stripCards > 0) {
    record('Home · score / live strip', 'Pass', `${stripCards} mini-cards visible`)
  } else if (stripEmpty > 0) {
    record('Home · score / live strip', 'Fail', 'Strip shows empty status instead of cards', 'Major')
  } else {
    record('Home · score / live strip', 'Fail', 'Score strip missing cards and status', 'Major')
  }
  await shot(page, 'score-strip')

  // —— Top predictions ——
  const preds = page.locator('[aria-label="Top Predictions"]')
  if ((await preds.count()) === 0) {
    record('Home · Top Predictions', 'Fail', 'Widget missing', 'Major')
  } else {
    await preds.getByRole('tab', { name: 'Games' }).click()
    await page.waitForTimeout(200)
    const gamesItems = await preds.locator('li, .pred-row, .top-pick').count()
    await preds.getByRole('tab', { name: 'Players' }).click()
    await page.waitForTimeout(200)
    const playerItems = await preds.locator('li, .pred-row, .top-pick').count()
    await shot(page, 'top-predictions')
    record(
      'Home · Top Predictions',
      playerItems > 0 || gamesItems > 0 ? 'Pass' : 'Fail',
      `Players items≈${playerItems}, Games items≈${gamesItems}`,
      playerItems > 0 || gamesItems > 0 ? null : 'Major',
    )
  }

  // —— News ——
  const news = page.locator('[aria-label="Latest News"]')
  if ((await news.count()) === 0) {
    record('Home · Latest News', 'Fail', 'Widget missing', 'Major')
  } else {
    const items = await news.locator('li, article, .news-item').count()
    const more = news.getByRole('link', { name: /More NBA news/i })
    const href = (await more.count()) ? await more.getAttribute('href') : null
    await shot(page, 'news')
    record(
      'Home · Latest News',
      items > 0 ? 'Pass' : 'Fail',
      `${items} items; more href=${href}`,
      items > 0 ? null : 'Major',
    )
  }

  // —— Theme ——
  const themeBtn = page.getByRole('button', { name: /Switch to dark mode|Switch to light mode/i }).first()
  if ((await themeBtn.count()) === 0) {
    record('Theme toggle', 'Fail', 'Theme button missing', 'Critical')
  } else {
    const beforeLabel = await themeBtn.getAttribute('aria-label')
    await themeBtn.click()
    await page.waitForTimeout(450)
    const afterLabel = await themeBtn.getAttribute('aria-label')
    const darkAttr = await page.evaluate(() => {
      const root = document.documentElement
      return root.getAttribute('data-theme') || root.className
    })
    await shot(page, 'theme-dark')
    await themeBtn.click()
    await page.waitForTimeout(350)
    const flipped = beforeLabel !== afterLabel
    record(
      'Theme toggle',
      flipped ? 'Pass' : 'Fail',
      `"${beforeLabel}" → "${afterLabel}"; darkAttr=${darkAttr}`,
      flipped ? null : 'Major',
    )
  }

  // —— GameDetail (projected) ——
  let gameHref = null
  const row = page.locator('.live-list .live-row').first()
  if ((await row.count()) === 0) {
    record('GameDetail · projected flow', 'Blocked', 'No upcoming game rows to open', 'Critical')
  } else {
    await row.click()
    await page.waitForURL(/\/game\//, { timeout: 20000 })
    gameHref = page.url()
    await page.waitForSelector('.match-header, .prob-grid, .status.error', { timeout: 25000 })
    // allow deferred ≥2s
    await page.waitForTimeout(500)
    const stillSk = await page.locator('.detail-feed [aria-busy="true"], .sk-prob').count()
    if (stillSk > 0) {
      await page.waitForSelector('.prob-grid, .brief, .status.error', { timeout: 20000 })
    }
    await shot(page, 'gamedetail')

    const errText = ((await page.locator('.status.error').first().textContent().catch(() => '')) || '').trim()
    const hasProb = (await page.locator('.prob-grid').count()) > 0
    const hasBrief = (await page.locator('[aria-label="Advisory brief"], .brief').count()) > 0
    if (!hasProb && /restricted|failed|Could not/i.test(errText)) {
      record('GameDetail · win probs / brief', 'Fail', `Unexpected error: ${errText}`, 'Critical')
    } else {
      record(
        'GameDetail · win probs / brief',
        hasProb && hasBrief ? 'Pass' : 'Fail',
        `prob=${hasProb} brief=${hasBrief} err="${errText}"`,
        hasProb && hasBrief ? null : 'Major',
      )
    }

    // Advanced sheet
    const advBtn = page.getByRole('button', { name: /^Advanced$/i })
    if ((await advBtn.count()) === 0) {
      record('GameDetail · Advanced sheet', 'Fail', 'Advanced button missing', 'Major')
    } else {
      await advBtn.click()
      await page.waitForSelector('[role="dialog"]', { timeout: 5000 })
      const advText = await page.locator('[role="dialog"]').innerText()
      await shot(page, 'gamedetail-advanced')
      await page.keyboard.press('Escape')
      await page.waitForTimeout(200)
      record(
        'GameDetail · Advanced sheet',
        /Advanced|driver|feature|impact/i.test(advText) ? 'Pass' : 'Fail',
        `Dialog opened (${advText.slice(0, 120).replace(/\s+/g, ' ')}…)`,
        /Advanced|driver|feature|impact/i.test(advText) ? null : 'Major',
      )
    }

    // Explainability
    const explainBtn = page.getByRole('button', { name: /Explain|explainability|Why/i }).first()
    if ((await explainBtn.count()) === 0) {
      // try footer explain section button
      const alt = page.locator('.explain-footer button').first()
      if ((await alt.count()) === 0) {
        record('GameDetail · explainability', 'Fail', 'Explainability control missing', 'Major')
      } else {
        await alt.click()
        await page.waitForSelector('[role="dialog"]', { timeout: 5000 })
        const t = await page.locator('[role="dialog"]').innerText()
        await shot(page, 'gamedetail-explain')
        await page.keyboard.press('Escape')
        record(
          'GameDetail · explainability',
          /feature|explain|impact|weight/i.test(t) ? 'Pass' : 'Fail',
          t.slice(0, 140).replace(/\s+/g, ' '),
          /feature|explain|impact|weight/i.test(t) ? null : 'Major',
        )
      }
    } else {
      await explainBtn.click()
      await page.waitForSelector('[role="dialog"]', { timeout: 5000 })
      const t = await page.locator('[role="dialog"]').innerText()
      await shot(page, 'gamedetail-explain')
      await page.keyboard.press('Escape')
      record(
        'GameDetail · explainability',
        /feature|explain|impact|weight|Top/i.test(t) ? 'Pass' : 'Fail',
        t.slice(0, 140).replace(/\s+/g, ' '),
        /feature|explain|impact|weight|Top/i.test(t) ? null : 'Major',
      )
    }

    // Away / Home / H2H (tabs use team abbrs + "Head-to-head")
    const teamTabs = page.getByRole('tablist', { name: 'Team view' }).first()
    if ((await teamTabs.count()) === 0) {
      record('GameDetail · Away/Home/H2H', 'Fail', 'Team view switcher missing', 'Major')
    } else {
      const tabs = teamTabs.getByRole('tab')
      const tabCount = await tabs.count()
      if (tabCount < 3) {
        record('GameDetail · Away/Home/H2H', 'Fail', `Expected 3 tabs, got ${tabCount}`, 'Major')
      } else {
        await tabs.nth(0).click()
        await page.waitForTimeout(200)
        const awayTitle = ((await page.locator('.players h3, .box-score-title, .players .section-head + *').first().textContent().catch(() => '')) || '')
        await tabs.nth(1).click()
        await page.waitForTimeout(200)
        await tabs.nth(2).click()
        await page.waitForTimeout(400)
        const h2h = (await page.locator('.h2h-scorebar, .h2h-rows, [aria-label="Team stats"], [aria-label="Shooting"]').count()) > 0
        const labels = []
        for (let i = 0; i < tabCount; i++) labels.push(((await tabs.nth(i).textContent()) || '').trim())
        await shot(page, 'gamedetail-h2h')
        record(
          'GameDetail · Away/Home/H2H',
          h2h ? 'Pass' : 'Fail',
          h2h
            ? `Tabs [${labels.join(', ')}] — H2H compare rendered`
            : `Tabs [${labels.join(', ')}] — H2H UI missing (awayTitle sample="${awayTitle.slice(0, 40)}")`,
          h2h ? null : 'Major',
        )
      }
    }
  }

  // —— Live restriction + box ——
  let livePayload = null
  try {
    livePayload = await apiJson('/games/live')
  } catch (err) {
    record('GameDetail · live restriction + box', 'Blocked', `API /games/live failed: ${err}`, 'Major')
  }
  if (livePayload) {
    const liveOrFinal = (livePayload.games || []).filter((g) => {
      const s = String(g.status || '').toLowerCase()
      return (s === 'live' || s === 'final') && Number(g.home_team_id) > 0 && Number(g.away_team_id) > 0
    })
    if (liveOrFinal.length === 0) {
      record(
        'GameDetail · live restriction + box',
        'Blocked',
        'No live/final games with team ids in /games/live at test time — cannot exercise restriction/box path',
        'Major',
      )
    } else {
      const g = liveOrFinal[0]
      const id = encodeURIComponent(String(g.prediction_game_id || g.game_id || g.espn_event_id))
      const url = `${BASE}/game/${id}?home=${g.home_team_id}&away=${g.away_team_id}&model=champion`
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 })
      await page.waitForTimeout(2500)
      const msg = ((await page.locator('.status.error').first().textContent().catch(() => '')) || '').trim()
      const restricted = /restricted to future scheduled games/i.test(msg)
      const box = (await page.locator('[aria-label="Live box score"], .players').count()) > 0
      const table = (await page.locator('.box-score, table, .h2h-rows').count()) > 0
      await shot(page, 'gamedetail-live')
      const ok = restricted && (box || table)
      record(
        'GameDetail · live restriction + box',
        ok ? 'Pass' : 'Fail',
        `status=${g.status} restricted=${restricted} boxish=${box || table} msg="${msg}"`,
        ok ? null : 'Critical',
      )
    }
  }

  // —— Footer How predictions / Privacy / Terms ——
  await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' })
  await page.locator('#slate-search').waitFor({ state: 'visible', timeout: 20000 })
  await page.locator('.site-footer').scrollIntoViewIfNeeded()
  const howBtn = page.getByRole('button', { name: /How predictions work/i })
  if ((await howBtn.count()) === 0) {
    record('Footer · How predictions work', 'Fail', 'Button missing', 'Major')
  } else {
    await howBtn.click()
    await page.waitForSelector('.how-predictions', { timeout: 5000 })
    const howText = await page.locator('.how-predictions').innerText()
    await shot(page, 'footer-how')
    const readable = /Champion|Baseline|feature/i.test(howText)
    const rawVars = /home_team_id|feature_as_of|win_prob_raw/i.test(howText)
    await page.keyboard.press('Escape')
    record(
      'Footer · How predictions work',
      readable && !rawVars ? 'Pass' : 'Fail',
      readable && !rawVars ? 'Readable champion/baseline/feature copy' : `readable=${readable} rawVars=${rawVars}`,
      readable && !rawVars ? null : 'Major',
    )
  }

  await page.goto(`${BASE}/privacy`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.legal-page h1', { timeout: 10000 })
  const privacy = await page.locator('.legal-page').innerText()
  await shot(page, 'privacy')
  record(
    'Footer · Privacy page',
    privacy.length > 400 && !/lorem ipsum|TODO|placeholder/i.test(privacy) ? 'Pass' : 'Fail',
    `len=${privacy.length}`,
    privacy.length > 400 ? null : 'Major',
  )

  await page.goto(`${BASE}/terms`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.legal-page h1', { timeout: 10000 })
  const terms = await page.locator('.legal-page').innerText()
  await shot(page, 'terms')
  record(
    'Footer · Terms page',
    terms.length > 400 && !/lorem ipsum|TODO|placeholder/i.test(terms) ? 'Pass' : 'Fail',
    `len=${terms.length}`,
    terms.length > 400 ? null : 'Major',
  )

  if (consoleErrors.length) {
    const unique = [...new Set(consoleErrors)].slice(0, 6)
    record('Console errors', 'Fail', unique.join(' || '), 'Minor')
  } else {
    record('Console errors', 'Pass', 'None observed')
  }

  await browser.close()

  const summary = {
    base: BASE,
    api: API,
    branch: 'changes-home-qa-layout-d372',
    pr: 'https://github.com/KhaNguyen-Q/NBAPREDICTLITE/pull/10',
    results,
    blockers,
    shots,
    gameHref,
  }
  writeFileSync(join(STORE, 'internal', 'full-site-playwright-qa-raw.json'), JSON.stringify(summary, null, 2))
  console.log(JSON.stringify({ blockers, results, shots }, null, 2))
  return summary
}

main().catch((err) => {
  console.error('FATAL', err)
  process.exit(2)
})
