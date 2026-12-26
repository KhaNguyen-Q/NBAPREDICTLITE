import assert from 'node:assert/strict'
import { test } from 'node:test'
import { formatPublished, newsStatusLabel, normalizeNewsSnapshot } from './newsFeed.ts'

test('normalizeNewsSnapshot keeps article links and drops bad rows', () => {
  const feed = normalizeNewsSnapshot({
    generated_at_utc: '2026-12-26T22:48:11Z',
    source: 'espn',
    items: [
      { id: 'news-1', title: 'Celtics win streak', url: 'https://www.espn.com/nba/story/_/id/1/x', published_at_utc: '2026-12-26T19:40:24Z' },
      { title: 'No link', url: '' },
      { title: 'Bad scheme', url: 'javascript:alert(1)' },
    ],
  })
  assert.ok(feed)
  assert.equal(feed.items.length, 1)
  assert.equal(feed.items[0].url, 'https://www.espn.com/nba/story/_/id/1/x')
  assert.equal(feed.updatedAt, '2026-12-26T22:48:11Z')
})

test('normalizeNewsSnapshot returns null for empty or missing snapshots', () => {
  assert.equal(normalizeNewsSnapshot(null), null)
  assert.equal(normalizeNewsSnapshot({ items: [] }), null)
  assert.equal(normalizeNewsSnapshot({ available: false, items: [] }), null)
})

test('formatPublished uses the real publish time', () => {
  const now = new Date(2026, 11, 26, 18, 0)
  const today = new Date(2026, 11, 26, 16, 15).toISOString()
  const yesterday = new Date(2026, 11, 25, 18, 53).toISOString()
  const older = new Date(2026, 11, 20, 9, 0).toISOString()
  assert.match(formatPublished(today, now), /^Today · /)
  assert.match(formatPublished(yesterday, now), /^Yesterday · /)
  assert.match(formatPublished(older, now), /^Dec 20 · /)
  assert.equal(formatPublished(null, now), '')
  assert.equal(formatPublished('not a date', now), '')
})

test('status label never says refreshed when there is no snapshot', () => {
  assert.equal(newsStatusLabel(null, 'unavailable'), 'Headlines unavailable right now')
  assert.equal(newsStatusLabel(null, 'loading'), 'Loading headlines…')
  const label = newsStatusLabel(
    { items: [{ id: '1', title: 't', url: 'https://x.test' }], updatedAt: new Date(2026, 11, 26, 17, 48).toISOString(), source: 'espn' },
    'ready',
    new Date(2026, 11, 26, 18, 0),
  )
  assert.match(label, /^Updated today · /)
  assert.doesNotMatch(label, /refreshed/i)
})
