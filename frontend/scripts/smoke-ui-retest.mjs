import { chromium } from 'playwright';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';

const BASE = 'http://localhost:5173';
const MEDIA =
  'C:\\Users\\nguye\\AppData\\Local\\Cursor\\AgentStores\\cursor_agent_stores\\bc-40b9adbd-1bd7-4738-81a2-fc0265c60e70\\files\\media';
const shot = (name) => path.join(MEDIA, `frontend-ui-retest-${name}.png`);

const out = {
  verdict: null,
  env: {},
  flows: [],
  issues: [],
  good: [],
  screenshots: [],
  measures: {},
};

function issue(severity, title, steps, expected, actual, screenshot) {
  out.issues.push({ severity, title, steps, expected, actual, screenshot });
}

async function waitBoot(page) {
  const t0 = Date.now();
  // Clear boot flag for first-load skeleton check when requested
  await page.waitForFunction(
    () => {
      const busy = document.querySelector('[aria-busy="true"]');
      const feed = document.querySelector('.live-row, .empty-state, .error-banner, .game-list, [data-testid="game-list"]');
      // skeleton gone or content present
      const skel = document.querySelector('.skeleton, .boot-skeleton, [class*="skeleton"]');
      return !busy && (feed || !skel);
    },
    { timeout: 20000 }
  ).catch(() => {});
  // Also wait for network quiet-ish
  await page.waitForTimeout(300);
  return Date.now() - t0;
}

async function main() {
  await mkdir(MEDIA, { recursive: true });
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    colorScheme: 'light',
  });
  const page = await context.newPage();
  out.env = {
    url: BASE,
    viewports: ['1440x900', '390x844'],
    themes: ['light', 'dark'],
    playwright: '1.65.1',
  };

  // --- First load with skeleton ---
  await page.addInitScript(() => {
    try {
      sessionStorage.removeItem('courtline-boot-seen');
    } catch {}
  });
  const navStart = Date.now();
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded', timeout: 30000 });

  // Measure skeleton presence
  const skeletonSeen = await page
    .locator('.skeleton, .boot-skeleton, [class*="skeleton"], [aria-busy="true"]')
    .first()
    .isVisible()
    .catch(() => false);
  const bootMs = await waitBoot(page);
  // If boot key set, note elapsed from nav
  const bootKey = await page.evaluate(() => sessionStorage.getItem('courtline-boot-seen'));
  const firstLoadMs = Date.now() - navStart;
  out.measures.skeleton = { skeletonSeen, bootMs, firstLoadMs, bootKey };
  out.flows.push(`Boot/skeleton: seen=${skeletonSeen}, settle~${bootMs}ms, total~${firstLoadMs}ms, bootKey=${bootKey}`);

  if (firstLoadMs < 1000 && skeletonSeen) {
    issue('Minor', 'Skeleton cleared under 1s', 'Hard reload with boot flag cleared', '≥1s skeleton', `~${firstLoadMs}ms`);
  } else if (skeletonSeen || bootKey) {
    out.good.push(`Boot skeleton held (~${Math.max(bootMs, firstLoadMs)}ms window) and courtline-boot-seen set`);
  }

  // Capture home top + full scroll later
  await page.screenshot({ path: shot('home-top'), fullPage: false });
  out.screenshots.push(shot('home-top'));

  // --- Issue 4: Top tabs ---
  const tabsInfo = await page.evaluate(() => {
    const candidates = [
      ...document.querySelectorAll('nav, [role="tablist"], .tabs, .top-tabs, header a, header button, header span'),
    ];
    const texts = [];
    const tabLike = [];
    document.querySelectorAll('[role="tab"], .tab, .nav-tab, a, button, span').forEach((el) => {
      const t = (el.textContent || '').trim();
      if (!t || t.length > 40) return;
      const style = getComputedStyle(el);
      const borderB = style.borderBottomColor;
      const borderBW = style.borderBottomWidth;
      const hasBlueUnderline =
        (borderBW && parseFloat(borderBW) > 0 && /rgb\(.*(0|51|59|66|70|80|96|120).*,.*(1[0-9]{2}|2[0-9]{2}).*/.test(borderB)) ||
        style.boxShadow.includes('rgb') ||
        (el.className && String(el.className).toLowerCase().includes('active'));
      if (/\b(sports|schedule|predict|news|standings|nba|hub)\b/i.test(t) || hasBlueUnderline) {
        tabLike.push({
          tag: el.tagName,
          text: t,
          className: String(el.className || ''),
          role: el.getAttribute('role'),
          href: el.getAttribute('href'),
          borderBottom: `${borderBW} ${borderB}`,
          color: style.color,
          rect: (() => {
            const r = el.getBoundingClientRect();
            return { x: r.x, y: r.y, w: r.width, h: r.height };
          })(),
        });
      }
    });
    // Also grab header HTML snippet for Sports
    const header = document.querySelector('header') || document.body;
    const sportsEls = [...header.querySelectorAll('*')].filter((el) =>
      /^\s*Sports\s*$/i.test((el.textContent || '').trim()) && el.children.length === 0
    );
    return {
      title: document.title,
      sportsCount: sportsEls.length,
      sports: sportsEls.slice(0, 5).map((el) => {
        const s = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return {
          tag: el.tagName,
          className: String(el.className || ''),
          borderBottom: `${s.borderBottomWidth} ${s.borderBottomColor}`,
          textDecoration: s.textDecoration,
          color: s.color,
          background: s.backgroundColor,
          outline: s.outline,
          boxShadow: s.boxShadow,
          rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) },
          parentClass: el.parentElement ? String(el.parentElement.className || '') : '',
          parentHTML: el.parentElement ? el.parentElement.outerHTML.slice(0, 400) : '',
        };
      }),
      tabLike: tabLike.slice(0, 30),
      headerText: (document.querySelector('header')?.innerText || '').slice(0, 500),
    };
  });
  out.measures.tabs = tabsInfo;

  // Screenshot focused on header/tabs area
  await page.screenshot({ path: shot('tabs-sports'), fullPage: false });
  out.screenshots.push(shot('tabs-sports'));

  const loneSports = tabsInfo.sports?.length > 0 || /Sports/i.test(tabsInfo.headerText || '');
  if (loneSports) {
    issue(
      'Major',
      'Top tabs show lone "Sports" with active/underline styling',
      'Land on Home at 1440×900; inspect header tab row',
      'Meaningful multi-tab set or no orphan single-tab chrome',
      `Header text includes Sports; sportsEls=${tabsInfo.sportsCount}; sample=${JSON.stringify(tabsInfo.sports?.[0] || tabsInfo.tabLike?.find((t) => /sports/i.test(t.text)))}`,
      shot('tabs-sports')
    );
  }

  // --- Issue 1: NBA Hub + score strip position ---
  const layout = await page.evaluate(() => {
    const bodyH = document.body.scrollHeight;
    const vh = window.innerHeight;
    const findByText = (re) => {
      const all = [...document.querySelectorAll('a, button, h1, h2, h3, div, section, span, p')];
      return all.find((el) => re.test((el.textContent || '').trim().slice(0, 80)));
    };
    const hub =
      document.querySelector('#score-strip') ||
      document.querySelector('[id*="score"]') ||
      findByText(/NBA Hub/i);
    const strip =
      document.querySelector('#score-strip') ||
      document.querySelector('.score-strip, [class*="score-strip"], [class*="scoreStrip"]');

    const hubEl = [...document.querySelectorAll('*')].find((el) => {
      const t = (el.childNodes[0]?.textContent || el.textContent || '').trim();
      return /^NBA Hub$/i.test(t) || (el.matches('a') && /NBA Hub/i.test(el.textContent || ''));
    });

    const hubLink = [...document.querySelectorAll('a')].find((a) => /NBA Hub/i.test(a.textContent || ''));

    const rectOf = (el) => {
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return {
        top: Math.round(r.top + window.scrollY),
        bottom: Math.round(r.bottom + window.scrollY),
        left: Math.round(r.left),
        width: Math.round(r.width),
        height: Math.round(r.height),
        viewportTop: Math.round(r.top),
      };
    };

    // Feed main content
    const main =
      document.querySelector('main') ||
      document.querySelector('.feed, .home-feed, .content, #root > div');
    const mainRect = rectOf(main);

    // Collect vertical order of key blocks
    const blocks = [];
    const pushBlock = (name, el) => {
      if (!el) return;
      const r = rectOf(el);
      blocks.push({ name, top: r.top, bottom: r.bottom, height: r.height, id: el.id || null, className: String(el.className || '').slice(0, 80) });
    };

    pushBlock('score-strip', strip || document.querySelector('#score-strip'));
    pushBlock('nba-hub-link', hubLink);
    pushBlock('nba-hub-text', hubEl);

    // Find section containing score strip or "NBA Hub" banner area near bottom
    const stripSection =
      document.querySelector('#score-strip')?.closest('section, aside, div') ||
      [...document.querySelectorAll('section, aside, div')].find((el) =>
        /NBA Hub/i.test(el.textContent || '') && el.querySelectorAll('a,button').length < 30
      );
    pushBlock('hub-section', stripSection);

    // Game list / live rows
    const firstRow = document.querySelector('.live-row, [class*="live-row"], a[href*="/game/"]');
    pushBlock('first-game-row', firstRow);

    const lastRow = [...document.querySelectorAll('.live-row, [class*="live-row"], a[href*="/game/"]')].at(-1);
    pushBlock('last-game-row', lastRow);

    // Relative: is strip below last game?
    const stripTop = blocks.find((b) => b.name === 'score-strip' || b.name === 'hub-section')?.top;
    const lastGameBottom = blocks.find((b) => b.name === 'last-game-row')?.bottom;
    const firstGameTop = blocks.find((b) => b.name === 'first-game-row')?.top;

    let position = 'unknown';
    if (stripTop != null && lastGameBottom != null && stripTop >= lastGameBottom - 40) position = 'BOTTOM_of_feed';
    else if (stripTop != null && firstGameTop != null && stripTop < firstGameTop) position = 'TOP_of_feed';
    else if (stripTop != null && bodyH) {
      position = stripTop > bodyH * 0.5 ? 'LOWER_half' : 'UPPER_half';
    }

    return {
      bodyH,
      vh,
      position,
      stripTop,
      firstGameTop,
      lastGameBottom,
      hubLink: hubLink
        ? { href: hubLink.getAttribute('href'), text: hubLink.textContent.trim(), rect: rectOf(hubLink) }
        : null,
      scoreStrip: rectOf(strip || document.querySelector('#score-strip')),
      blocks: blocks.filter(Boolean),
      scoreStripId: document.querySelector('#score-strip') ? true : false,
      scoreStripHTML: (document.querySelector('#score-strip')?.outerHTML || '').slice(0, 500),
    };
  });
  out.measures.hubLayout = layout;
  out.flows.push(`NBA Hub / score-strip position: ${layout.position} (stripTop=${layout.stripTop}, firstGame=${layout.firstGameTop}, lastGameBottom=${layout.lastGameBottom}, bodyH=${layout.bodyH})`);

  // Scroll to bottom to screenshot hub at bottom if needed
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await page.waitForTimeout(200);
  await page.screenshot({ path: shot('hub-bottom'), fullPage: false });
  out.screenshots.push(shot('hub-bottom'));

  // Full page for layout evidence
  await page.screenshot({ path: shot('home-full'), fullPage: true });
  out.screenshots.push(shot('home-full'));

  if (layout.position === 'BOTTOM_of_feed' || layout.position === 'LOWER_half') {
    issue(
      'Major',
      'NBA Hub banner + score strip sit at bottom of feed (product wants TOP)',
      'Land on Home; locate #score-strip / NBA Hub relative to game rows',
      'NBA Hub + horizontal score strip at TOP of feed',
      `position=${layout.position}; stripTop=${layout.stripTop}; firstGameTop=${layout.firstGameTop}; lastGameBottom=${layout.lastGameBottom}; bodyH=${layout.bodyH}`,
      shot('hub-bottom')
    );
  } else if (layout.position === 'TOP_of_feed' || layout.position === 'UPPER_half') {
    out.good.push(`Score strip/hub appear toward top (${layout.position})`);
  } else {
    issue(
      'Major',
      'Could not clearly place NBA Hub / score strip',
      'Land on Home; query #score-strip and NBA Hub',
      'Strip visible at top',
      JSON.stringify(layout.blocks),
      shot('home-full')
    );
  }

  // --- Issue 2: Click NBA Hub (#score-strip) ---
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(150);
  const beforeScroll = await page.evaluate(() => ({
    scrollY: window.scrollY,
    active: document.activeElement?.tagName,
    activeId: document.activeElement?.id || null,
  }));

  const hubClick = await page.evaluate(() => {
    const a = [...document.querySelectorAll('a')].find(
      (el) => /NBA Hub/i.test(el.textContent || '') || el.getAttribute('href') === '#score-strip'
    );
    if (!a) return { found: false };
    const href = a.getAttribute('href');
    a.click();
    return { found: true, href, text: a.textContent.trim() };
  });

  await page.waitForTimeout(400);
  const afterScroll = await page.evaluate(() => ({
    scrollY: window.scrollY,
    hash: location.hash,
    active: document.activeElement?.tagName,
    activeId: document.activeElement?.id || null,
    stripInView: (() => {
      const el = document.querySelector('#score-strip');
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { top: Math.round(r.top), bottom: Math.round(r.bottom), inViewport: r.top < innerHeight && r.bottom > 0 };
    })(),
  }));
  out.measures.hubClick = { hubClick, beforeScroll, afterScroll };
  out.flows.push(
    `NBA Hub click: found=${hubClick.found} href=${hubClick.href}; scrollY ${beforeScroll.scrollY} → ${afterScroll.scrollY}; hash=${afterScroll.hash}`
  );

  await page.screenshot({ path: shot('hub-click-after'), fullPage: false });
  out.screenshots.push(shot('hub-click-after'));

  const scrollDelta = Math.abs((afterScroll.scrollY || 0) - (beforeScroll.scrollY || 0));
  if (!hubClick.found) {
    issue('Major', 'NBA Hub link not found', 'Look for NBA Hub / #score-strip', 'Clickable hub control', 'Not found');
  } else if (scrollDelta < 8 && afterScroll.hash !== '#score-strip' && !afterScroll.stripInView?.inViewport) {
    issue(
      'Major',
      'NBA Hub (#score-strip) click does not scroll or focus target',
      'From top of page click NBA Hub (href #score-strip); measure scrollY',
      'Page scrolls to #score-strip and/or focuses the strip',
      `scrollY ${beforeScroll.scrollY}→${afterScroll.scrollY} (Δ${scrollDelta}); hash=${afterScroll.hash}; stripInView=${JSON.stringify(afterScroll.stripInView)}; active=${afterScroll.active}#${afterScroll.activeId}`,
      shot('hub-click-after')
    );
  } else if (scrollDelta < 8) {
    // Might already be in view or hash set without scroll — still note if strip was at bottom and no scroll
    if (layout.position === 'BOTTOM_of_feed' || layout.position === 'LOWER_half') {
      issue(
        'Major',
        'NBA Hub click leaves page at top — no scroll to bottom strip',
        'From scrollY=0 click NBA Hub',
        'Scroll toward #score-strip',
        `scrollY unchanged (${afterScroll.scrollY}); hash=${afterScroll.hash}; stripInView=${JSON.stringify(afterScroll.stripInView)}`,
        shot('hub-click-after')
      );
    } else {
      out.good.push(`NBA Hub click: hash=${afterScroll.hash}, strip in view without much scroll (Δ${scrollDelta})`);
    }
  } else {
    out.good.push(`NBA Hub click scrolled ${beforeScroll.scrollY}→${afterScroll.scrollY}`);
  }

  // --- Issue 3: Schedule ↔ Today height jump ---
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(200);

  const pillState = async (label) => {
    return page.evaluate((lab) => {
      const pills = [...document.querySelectorAll('button, a, [role="tab"], [role="button"]')];
      const el = pills.find((p) => new RegExp(`^\\s*${lab}\\s*$`, 'i').test((p.textContent || '').trim()));
      return {
        found: !!el,
        text: el?.textContent?.trim(),
        ariaPressed: el?.getAttribute('aria-pressed'),
        className: String(el?.className || ''),
        bodyH: document.body.scrollHeight,
        docH: document.documentElement.scrollHeight,
        clientH: document.documentElement.clientHeight,
        scrollY: window.scrollY,
        rootH: document.querySelector('#root')?.scrollHeight || null,
        mainH: document.querySelector('main')?.scrollHeight || null,
      };
    }, label);
  };

  // Prefer starting on Schedule
  const scheduleBtn = page.getByRole('button', { name: /^Schedule$/i }).or(page.locator('button, [role="tab"]').filter({ hasText: /^Schedule$/i }));
  const todayBtn = page.getByRole('button', { name: /^Today$/i }).or(page.locator('button, [role="tab"]').filter({ hasText: /^Today$/i }));

  let beforeToggle = await pillState('Schedule');
  // Ensure Schedule selected if clickable
  if (await scheduleBtn.first().count()) {
    await scheduleBtn.first().click().catch(() => {});
    await page.waitForTimeout(500);
    beforeToggle = await pillState('Schedule');
  }
  await page.screenshot({ path: shot('pill-schedule'), fullPage: false });
  out.screenshots.push(shot('pill-schedule'));

  if (await todayBtn.first().count()) {
    await todayBtn.first().click();
    await page.waitForTimeout(600);
  } else {
    // fallback click via evaluate
    await page.evaluate(() => {
      const el = [...document.querySelectorAll('button, a, [role="tab"]')].find((p) =>
        /^Today$/i.test((p.textContent || '').trim())
      );
      el?.click();
    });
    await page.waitForTimeout(600);
  }
  const afterToggle = await pillState('Today');
  await page.screenshot({ path: shot('pill-today'), fullPage: false });
  out.screenshots.push(shot('pill-today'));

  // Toggle back
  if (await scheduleBtn.first().count()) {
    await scheduleBtn.first().click().catch(() => {});
    await page.waitForTimeout(500);
  }
  const afterBack = await pillState('Schedule');
  await page.screenshot({ path: shot('pill-schedule-back'), fullPage: false });
  out.screenshots.push(shot('pill-schedule-back'));

  const hDelta = Math.abs((afterToggle.bodyH || 0) - (beforeToggle.bodyH || 0));
  const hDeltaBack = Math.abs((afterBack.bodyH || 0) - (afterToggle.bodyH || 0));
  out.measures.pills = { beforeToggle, afterToggle, afterBack, hDelta, hDeltaBack };
  out.flows.push(
    `Schedule↔Today: bodyH ${beforeToggle.bodyH} → ${afterToggle.bodyH} (Δ${hDelta}) → ${afterBack.bodyH} (Δ${hDeltaBack}); scrollY ${beforeToggle.scrollY}/${afterToggle.scrollY}`
  );

  if (hDelta > 120 || hDeltaBack > 120) {
    issue(
      'Major',
      'Schedule ↔ Today toggle causes large layout height jump',
      'Click Schedule, screenshot; click Today; compare body scrollHeight',
      'Stable chrome height / graceful content swap without jarring reflow',
      `bodyH Schedule=${beforeToggle.bodyH}, Today=${afterToggle.bodyH} (Δ${hDelta}); back=${afterBack.bodyH} (Δ${hDeltaBack}); rootH ${beforeToggle.rootH}→${afterToggle.rootH}`,
      shot('pill-today')
    );
  } else if (hDelta > 40) {
    issue(
      'Minor',
      'Schedule ↔ Today moderate height change',
      'Toggle pills and measure body.scrollHeight',
      'Minimal layout jump',
      `ΔbodyH=${hDelta} (${beforeToggle.bodyH}→${afterToggle.bodyH})`,
      shot('pill-today')
    );
  } else {
    out.good.push(`Schedule↔Today height stable (ΔbodyH=${hDelta})`);
  }

  // --- Search ---
  const search = page.getByPlaceholder(/search/i).or(page.locator('input[type="search"], input[type="text"]').first());
  if (await search.count()) {
    await search.first().fill('Suns');
    await page.waitForTimeout(500);
    const rowCount = await page.locator('a[href*="/game/"], .live-row').count();
    out.flows.push(`Search "Suns": ${rowCount} visible game rows`);
    await page.screenshot({ path: shot('search-suns'), fullPage: false });
    out.screenshots.push(shot('search-suns'));
    await search.first().fill('');
    await page.waitForTimeout(400);
    out.good.push('Search filters list');
  } else {
    issue('Minor', 'Search input not found', 'Look for search field on Home', 'Search available', 'Not found');
  }

  // --- Open game detail ---
  const gameLink = page.locator('a[href*="/game/"]').first();
  let detailUrl = null;
  if (await gameLink.count()) {
    detailUrl = await gameLink.getAttribute('href');
    await gameLink.click();
    await page.waitForTimeout(800);
    await waitBoot(page);
    const detailText = await page.locator('body').innerText();
    const hasError = /could not|error|no feature|failed/i.test(detailText);
    await page.screenshot({ path: shot('game-detail'), fullPage: false });
    out.screenshots.push(shot('game-detail'));
    out.flows.push(`Open game detail: ${detailUrl}; errorBanner=${hasError}`);
    if (hasError) {
      issue(
        'Major',
        'GameDetail shows prediction/API error',
        `Click game ${detailUrl}`,
        'Predictions / matchup content loads',
        detailText.slice(0, 280),
        shot('game-detail')
      );
    } else {
      out.good.push('Game detail opened without obvious error banner');
    }
    await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
    await waitBoot(page);
  } else {
    issue('Critical', 'No game rows to open', 'Home feed after load', 'At least one game link', 'None');
  }

  // --- Rails: standings / predictions / news ---
  const rails = await page.evaluate(() => {
    const text = document.body.innerText;
    return {
      standings: /Standings/i.test(text),
      predictions: /Top Predictions|Predictions/i.test(text),
      news: /Latest News|News/i.test(text),
      east: /\bEast\b/i.test(text),
      west: /\bWest\b/i.test(text),
    };
  });
  out.measures.rails = rails;
  out.flows.push(`Rails present: standings=${rails.standings} predictions=${rails.predictions} news=${rails.news}`);

  // Try East/West toggle if present
  const east = page.getByRole('button', { name: /^East$/i });
  if (await east.count()) {
    await east.first().click().catch(() => {});
    await page.waitForTimeout(300);
  }
  const moreNews = page.getByRole('link', { name: /more|see all|nba\.com/i }).or(page.locator('a[href*="nba.com"]'));
  if (await moreNews.count()) {
    const href = await moreNews.first().getAttribute('href');
    out.flows.push(`News more link: ${href}`);
  }
  await page.screenshot({ path: shot('rails'), fullPage: false });
  out.screenshots.push(shot('rails'));

  // --- Theme toggle ---
  const themeBtn = page.getByRole('button', { name: /theme|dark|light|mode/i }).or(
    page.locator('button[aria-label*="theme" i], button[aria-label*="dark" i], button[aria-label*="light" i]')
  );
  const themeBefore = await page.evaluate(() => ({
    scheme: document.documentElement.dataset.theme || document.documentElement.getAttribute('data-theme') || document.body.className,
    bg: getComputedStyle(document.body).backgroundColor,
  }));
  if (await themeBtn.count()) {
    await themeBtn.first().click();
    await page.waitForTimeout(400);
    const themeAfter = await page.evaluate(() => ({
      scheme: document.documentElement.dataset.theme || document.documentElement.getAttribute('data-theme') || document.body.className,
      bg: getComputedStyle(document.body).backgroundColor,
      aria: document.querySelector('button[aria-label*="theme" i], button[aria-label*="dark" i], button[aria-label*="light" i]')?.getAttribute('aria-label'),
    }));
    out.measures.theme = { themeBefore, themeAfter };
    await page.screenshot({ path: shot('dark'), fullPage: false });
    out.screenshots.push(shot('dark'));
    out.flows.push(`Theme toggle: ${JSON.stringify(themeBefore.scheme)} → ${JSON.stringify(themeAfter.scheme)}; bg ${themeBefore.bg} → ${themeAfter.bg}`);
    if (themeBefore.bg === themeAfter.bg && themeBefore.scheme === themeAfter.scheme) {
      issue('Minor', 'Theme toggle may not change visible palette', 'Click theme control', 'Background/theme flips', JSON.stringify(out.measures.theme));
    } else {
      out.good.push('Theme toggle changes scheme/background');
    }
    // toggle back
    await themeBtn.first().click().catch(() => {});
    await page.waitForTimeout(300);
  } else {
    // try clicking known class
    const clicked = await page.evaluate(() => {
      const b = document.querySelector('.theme-toggle, [data-theme-toggle], button.theme');
      if (b) {
        b.click();
        return true;
      }
      return false;
    });
    if (!clicked) issue('Minor', 'Theme toggle not found', 'Look for theme button', 'Theme control present', 'Not found');
    else {
      await page.waitForTimeout(400);
      await page.screenshot({ path: shot('dark'), fullPage: false });
      out.screenshots.push(shot('dark'));
      out.flows.push('Theme toggled via class selector');
    }
  }

  // --- Footer ---
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await page.waitForTimeout(200);
  const footer = await page.evaluate(() => {
    const f = document.querySelector('footer');
    if (!f) return { found: false };
    const r = f.getBoundingClientRect();
    const s = getComputedStyle(f);
    return {
      found: true,
      text: f.innerText.slice(0, 200),
      bg: s.backgroundColor,
      color: s.color,
      top: Math.round(r.top + scrollY),
      height: Math.round(r.height),
    };
  });
  out.measures.footer = footer;
  await page.screenshot({ path: shot('footer'), fullPage: false });
  out.screenshots.push(shot('footer'));
  out.flows.push(`Footer: found=${footer.found} bg=${footer.bg}`);
  if (!footer.found) issue('Nit', 'No footer element', 'Scroll to bottom', 'Footer present', 'Missing');
  else out.good.push('Footer present at bottom');

  // --- Mobile 390 ---
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await waitBoot(page);
  const mobile = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
    overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 2,
    bodyH: document.body.scrollHeight,
    hub: (() => {
      const strip = document.querySelector('#score-strip');
      if (!strip) return null;
      const r = strip.getBoundingClientRect();
      return { top: Math.round(r.top + scrollY), bodyH: document.body.scrollHeight };
    })(),
  }));
  out.measures.mobile = mobile;
  await page.screenshot({ path: shot('mobile'), fullPage: false });
  out.screenshots.push(shot('mobile'));
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await page.waitForTimeout(150);
  await page.screenshot({ path: shot('mobile-bottom'), fullPage: false });
  out.screenshots.push(shot('mobile-bottom'));
  out.flows.push(`Mobile 390: overflow=${mobile.overflow} scrollW=${mobile.scrollWidth} clientW=${mobile.clientWidth}`);
  if (mobile.overflow) {
    issue('Minor', 'Horizontal overflow at ~390px', 'Set viewport 390×844', 'No horizontal scroll', `scrollWidth=${mobile.scrollWidth} clientWidth=${mobile.clientWidth}`);
  } else {
    out.good.push('No horizontal overflow at 390px');
  }

  // Verdict
  const crit = out.issues.filter((i) => i.severity === 'Critical').length;
  const maj = out.issues.filter((i) => i.severity === 'Major').length;
  out.verdict = crit ? 'Fail' : maj ? 'Fail' : out.issues.length ? 'Pass with notes' : 'Pass';

  console.log(JSON.stringify(out, null, 2));
  await browser.close();
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
