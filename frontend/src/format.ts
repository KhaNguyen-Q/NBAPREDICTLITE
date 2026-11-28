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

export function confidenceBand(winProb: number): 'High' | 'Medium' | 'Low' {
  if (winProb >= 0.7) return 'High'
  if (winProb >= 0.6) return 'Medium'
  return 'Low'
}
