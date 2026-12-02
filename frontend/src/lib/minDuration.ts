/** Ensure async work (and its skeleton UI) stays visible at least `minMs`. */
export const SKELETON_MIN_MS = 2000

export function waitMs(ms: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms)
  })
}

export async function withMinDuration<T>(
  work: Promise<T>,
  minMs: number = SKELETON_MIN_MS,
): Promise<T> {
  const started = Date.now()
  try {
    const result = await work
    const remaining = minMs - (Date.now() - started)
    if (remaining > 0) await waitMs(remaining)
    return result
  } catch (err) {
    const remaining = minMs - (Date.now() - started)
    if (remaining > 0) await waitMs(remaining)
    throw err
  }
}
