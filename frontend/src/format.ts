export function formatPct(value: unknown, decimals = 1): string {
  const n = Number(value)
  if (!Number.isFinite(n)) return 'N/A'
  return `${(100 * n).toFixed(decimals)}%`
}

export function formatNumber(value: unknown, decimals = 1): string {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return n.toFixed(decimals)
}

/**
 * Strength of the lean, on the same thresholds as the API's advisory narrative (api/main.py
 * `_advisory_narrative`): the gap between the two win probabilities is 12+ points for a strong edge,
 * 6+ for a moderate one. Using one scale keeps the rail and the brief from contradicting each other.
 */
export function confidenceBand(winProb: number): 'Strong' | 'Moderate' | 'Tight' {
  const gapPoints = Math.abs(2 * winProb - 1) * 100
  if (gapPoints >= 12) return 'Strong'
  if (gapPoints >= 6) return 'Moderate'
  return 'Tight'
}
