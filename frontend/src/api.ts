import type {
  LiveBoxscoreResponse,
  LiveGamesResponse,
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

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: {
      Accept: 'application/json',
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers || {}),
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
    throw new Error(detail)
  }

  return response.json() as Promise<T>
}

export function getApiBaseUrl(): string {
  return API_URL
}

export function fetchUpcomingGames(limit = 50): Promise<UpcomingGamesResponse> {
  return requestJson<UpcomingGamesResponse>(`/upcoming-games?limit=${limit}`)
}

export function fetchStandings(conference: 'east' | 'west' | 'all' = 'all'): Promise<StandingsResponse> {
  return requestJson<StandingsResponse>(`/standings?conference=${conference}`)
}

export function fetchLiveGames(date?: string): Promise<LiveGamesResponse> {
  const q = date ? `?date=${encodeURIComponent(date)}` : ''
  return requestJson<LiveGamesResponse>(`/games/live${q}`)
}

export function fetchLiveBoxscore(eventId: string): Promise<LiveBoxscoreResponse> {
  return requestJson<LiveBoxscoreResponse>(
    `/games/live/${encodeURIComponent(eventId)}/boxscore`,
  )
}

export function fetchPlayerPhoto(playerId: number): Promise<PlayerPhotoResponse> {
  return requestJson<PlayerPhotoResponse>(`/players/${playerId}/photo`)
}

export function predictTeam(payload: TeamPredictionRequest): Promise<TeamPredictionResponse> {
  return requestJson<TeamPredictionResponse>('/predict/team', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function defaultModel(): ModelChoice {
  return 'champion'
}
