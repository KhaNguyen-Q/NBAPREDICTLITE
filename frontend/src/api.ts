import type { SlatePredictionResponse } from './lib/topPredictions'
import { normalizeNewsSnapshot, type NewsFeed } from './lib/newsFeed'
import type {
  LiveBoxscoreResponse,
  LiveGamesResponse,
  ModelCatalog,
  ModelChoice,
  PlayerPhotoResponse,
  StandingsResponse,
  TeamPredictionRequest,
  TeamPredictionResponse,
  UpcomingGamesResponse,
} from './types'

const rawApi = import.meta.env.VITE_API_URL as string | undefined
// Empty / relative (e.g. "/api") uses Vite proxy or same-origin deploy; absolute URL hits FastAPI directly.
const API_URL =
  rawApi === undefined || rawApi === null
    ? 'http://127.0.0.1:8000'
    : String(rawApi).replace(/\/$/, '')

/** Default budget for API calls. A hung request must surface as an error, never an endless skeleton. */
export const DEFAULT_TIMEOUT_MS = 15_000

export type ApiErrorKind = 'timeout' | 'network' | 'http'

export class ApiError extends Error {
  readonly kind: ApiErrorKind
  readonly status?: number

  constructor(kind: ApiErrorKind, message: string, status?: number) {
    super(message)
    this.name = 'ApiError'
    this.kind = kind
    this.status = status
  }
}

export interface RequestOptions extends RequestInit {
  /** Abort and reject with ApiError('timeout') after this many ms. */
  timeoutMs?: number
}

export function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && (err.name === 'AbortError' || err.name === 'TimeoutError')
}

async function requestJson<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { timeoutMs = DEFAULT_TIMEOUT_MS, signal: callerSignal, ...init } = options
  const controller = new AbortController()
  let timedOut = false
  const timer = window.setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  const forwardAbort = () => controller.abort()
  if (callerSignal?.aborted) controller.abort()
  callerSignal?.addEventListener('abort', forwardAbort, { once: true })

  try {
    const response = await fetch(`${API_URL}${path}`, {
      ...init,
      signal: controller.signal,
      headers: {
        Accept: 'application/json',
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        ...(init.headers || {}),
      },
    })

    if (!response.ok) {
      let detail = `${response.status} ${response.statusText}`
      try {
        const body = await response.json()
        if (body?.detail) {
          detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
        }
      } catch {
        // keep status text
      }
      throw new ApiError('http', detail, response.status)
    }

    // Read the body inside the try so a stalled body is also covered by the timeout.
    return (await response.json()) as T
  } catch (err) {
    if (err instanceof ApiError) throw err
    if (timedOut) {
      throw new ApiError(
        'timeout',
        `The prediction server took longer than ${Math.round(timeoutMs / 1000)}s to answer. It may be waking up.`,
      )
    }
    // Caller cancelled (unmount / navigation): rethrow the abort untouched so callers can ignore it.
    if (callerSignal?.aborted) throw err
    throw new ApiError('network', 'Could not reach the prediction server. Check your connection.')
  } finally {
    window.clearTimeout(timer)
    callerSignal?.removeEventListener('abort', forwardAbort)
  }
}

export function getApiBaseUrl(): string {
  return API_URL
}

// Static schedule published to R2 every data refresh and served by public-data-worker, which
// never sleeps. Lets the schedule render while a spun-down free Render instance cold-starts.
const SNAPSHOT_URL = String(import.meta.env.VITE_SNAPSHOT_URL ?? '').replace(/\/$/, '')
const SNAPSHOT_TIMEOUT_MS = 4000

let wakeStarted = false

/** Fire-and-forget request so Render starts booting before the user needs live data or predictions. */
export function wakeApi(): void {
  if (wakeStarted) return
  wakeStarted = true
  fetch(`${API_URL}/health`, { cache: 'no-store' }).catch(() => undefined)
}

async function fetchUpcomingSnapshot(limit: number): Promise<UpcomingGamesResponse | null> {
  if (!SNAPSHOT_URL) return null
  try {
    const response = await fetch(`${SNAPSHOT_URL}/upcoming_games.json`, {
      headers: { Accept: 'application/json' },
      signal: AbortSignal.timeout(SNAPSHOT_TIMEOUT_MS),
    })
    if (!response.ok) return null
    const payload = (await response.json()) as UpcomingGamesResponse
    // Same cutoff as the API: games dated today (UTC) or later.
    const todayUtc = new Date().toISOString().slice(0, 10)
    const games = (payload.games || []).filter((game) => game.game_date >= todayUtc).slice(0, limit)
    return games.length ? { games } : null
  } catch {
    return null
  }
}

export async function fetchUpcomingGames(limit = 50): Promise<UpcomingGamesResponse> {
  const snapshot = await fetchUpcomingSnapshot(limit)
  if (snapshot) return snapshot
  return requestJson<UpcomingGamesResponse>(`/upcoming-games?limit=${limit}`)
}

export function fetchStandings(conference: 'east' | 'west' | 'all' = 'all'): Promise<StandingsResponse> {
  return requestJson<StandingsResponse>(`/standings?conference=${conference}`)
}

export function fetchLiveGames(date?: string, options?: RequestOptions): Promise<LiveGamesResponse> {
  const q = date ? `?date=${encodeURIComponent(date)}` : ''
  return requestJson<LiveGamesResponse>(`/games/live${q}`, { timeoutMs: 8_000, ...options })
}

export function fetchLiveBoxscore(eventId: string, options?: RequestOptions): Promise<LiveBoxscoreResponse> {
  return requestJson<LiveBoxscoreResponse>(
    `/games/live/${encodeURIComponent(eventId)}/boxscore`,
    options,
  )
}

export function fetchPlayerPhoto(playerId: number): Promise<PlayerPhotoResponse> {
  return requestJson<PlayerPhotoResponse>(`/players/${playerId}/photo`)
}

/** Full payloads (projections + headlines) get a longer budget than the probability-only call. */
export const PREDICT_TIMEOUT_MS = 30_000

export function predictTeam(
  payload: TeamPredictionRequest,
  options?: RequestOptions,
): Promise<TeamPredictionResponse> {
  return requestJson<TeamPredictionResponse>('/predict/team', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: PREDICT_TIMEOUT_MS,
    ...options,
  })
}

export function fetchModelCatalog(options?: RequestOptions): Promise<ModelCatalog> {
  return requestJson<ModelCatalog>('/models', { timeoutMs: 8_000, ...options })
}

export function defaultModel(): ModelChoice {
  return 'champion'
}

export function fetchPredictSlate(
  model: string,
  limit = 20,
  options?: RequestOptions,
): Promise<SlatePredictionResponse> {
  const q = new URLSearchParams({ model, limit: String(limit) })
  return requestJson<SlatePredictionResponse>(`/predict/slate?${q.toString()}`, {
    timeoutMs: PREDICT_TIMEOUT_MS,
    ...options,
  })
}

async function fetchNewsSnapshot(): Promise<NewsFeed | null> {
  if (!SNAPSHOT_URL) return null
  try {
    const response = await fetch(`${SNAPSHOT_URL}/news.json`, {
      headers: { Accept: 'application/json' },
      signal: AbortSignal.timeout(SNAPSHOT_TIMEOUT_MS),
    })
    if (!response.ok) return null
    return normalizeNewsSnapshot(await response.json())
  } catch {
    return null
  }
}

/**
 * Headlines refreshed by the Data refresh workflow. Prefers the public R2 snapshot
 * (served by public-data-worker, which never sleeps), then the API copy of the same file.
 * Returns null when neither has headlines, so the card can say so instead of faking news.
 */
export async function fetchNews(): Promise<NewsFeed | null> {
  const snapshot = await fetchNewsSnapshot()
  if (snapshot) return snapshot
  try {
    return normalizeNewsSnapshot(await requestJson<unknown>('/news', { timeoutMs: 8_000 }))
  } catch {
    return null
  }
}
