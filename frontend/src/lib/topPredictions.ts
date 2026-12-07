import { resolveAbbr } from '../teams.ts'
import type { PlayerPrediction } from '../data/predictions.ts'
import type { UpcomingGame } from '../types.ts'

/** One scored game from GET /predict/slate. */
export interface SlatePredictionGame {
  game_id: string
  game_date?: string
  home_team_id: number
  away_team_id: number
  home_team_abbr?: string | null
  away_team_abbr?: string | null
  home_win_probability?: number
  away_win_probability?: number
  home_fair_moneyline?: number | string | null
  away_fair_moneyline?: number | string | null
  projection_status?: string
  projection_summary?: {
    home_points?: number
    away_points?: number
    projected_margin?: number
  } | null
  top_recommendation?: {
    player_id?: number | null
    player_name?: string
    photo_url?: string | null
    stat?: string
    projected_value?: number | string
    confidence_pct?: number
    team_side?: string
    team_id?: number | null
    team_abbr?: string | null
    game_id?: string
    home_team_id?: number
    away_team_id?: number
  } | null
}

export interface SlatePredictionResponse {
  model?: string
  model_label?: string
  games: SlatePredictionGame[]
  skipped?: number
  logged?: boolean
}

export interface PlayerFeedRow {
  id: string
  playerName: string
  teamAbbr: string
  playerId?: number
  photoUrl?: string
  line: string
  detail?: string
  confidencePct?: number
  gameId: string
  homeTeamId: number
  awayTeamId: number
  /** Present only on the canned fallback, which is labelled Sample in the UI. */
  sample?: boolean
  overOdds?: string
  underOdds?: string
  lean?: 'over' | 'under'
}

export interface GameFeedRow {
  gameId: string
  homeTeamId: number
  awayTeamId: number
  homeAbbr: string
  awayAbbr: string
  homeWinProbability?: number
  awayWinProbability?: number
  homeFairMoneyline?: number | string | null
  awayFairMoneyline?: number | string | null
  /** Model projected total (home + away points). Omitted when the API has no projection. */
  projectedTotal?: number
  homePoints?: number
  awayPoints?: number
  moneylineAbbr?: string
}

/** "Adebayo, Bam" in the source files becomes "Bam Adebayo" in the UI. */
export function displayPlayerName(name: string): string {
  const trimmed = name.trim()
  const comma = trimmed.match(/^([^,]+),\s+(.+)$/)
  return comma ? `${comma[2]} ${comma[1]}` : trimmed
}

/** The soonest slate game in which this team is home or away, or null if they are not playing. */
export function findSlateGameForTeam(
  games: UpcomingGame[],
  teamAbbr?: string | null,
  teamId?: number | null,
): UpcomingGame | null {
  const wantAbbr = resolveAbbr(teamAbbr) || (teamAbbr ? String(teamAbbr).toUpperCase() : null)
  for (const game of games) {
    if (teamId != null && (game.home_team_id === teamId || game.away_team_id === teamId)) {
      return game
    }
    const home = resolveAbbr(game.home_team_abbr || game.home_team_id)
    const away = resolveAbbr(game.away_team_abbr || game.away_team_id)
    if (wantAbbr && (wantAbbr === home || wantAbbr === away)) return game
  }
  return null
}

/**
 * Fallback only: keep sample players whose team is on the slate, attach that game,
 * and drop everyone else. Never pairs by list index.
 */
export function matchSamplePlayersToSlate(
  players: PlayerPrediction[],
  games: UpcomingGame[],
): PlayerFeedRow[] {
  const rows: PlayerFeedRow[] = []
  for (const player of players) {
    const game = findSlateGameForTeam(games, player.teamAbbr, undefined)
    if (!game) continue
    rows.push({
      id: player.id,
      playerName: player.playerName,
      teamAbbr: player.teamAbbr,
      playerId: player.playerId,
      photoUrl: player.photoUrl,
      line: player.line,
      gameId: String(game.game_id),
      homeTeamId: game.home_team_id,
      awayTeamId: game.away_team_id,
      sample: true,
      overOdds: player.overOdds,
      underOdds: player.underOdds,
      lean: player.lean,
    })
  }
  return rows
}

function numeric(value: number | string | null | undefined): number | undefined {
  if (value == null || value === '') return undefined
  const n = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(n) ? n : undefined
}

/** Real player rows from /predict/slate. Skips games with no recommendation. */
export function playerRowsFromSlate(
  slate: SlatePredictionResponse | null | undefined,
  limit = 6,
): PlayerFeedRow[] {
  if (!slate?.games?.length) return []
  const rows: PlayerFeedRow[] = []
  for (const game of slate.games) {
    const rec = game.top_recommendation
    if (!rec?.player_name || rec.projected_value == null || rec.stat == null) continue
    const homeId = rec.home_team_id ?? game.home_team_id
    const awayId = rec.away_team_id ?? game.away_team_id
    const gameId = String(rec.game_id || game.game_id)
    // The player's team must actually be in this game.
    const teamId = rec.team_id ?? null
    if (teamId != null && teamId !== homeId && teamId !== awayId) continue
    const value = numeric(rec.projected_value)
    const stat = String(rec.stat)
    rows.push({
      id: `${gameId}-${rec.player_id ?? rec.player_name}`,
      playerName: displayPlayerName(rec.player_name),
      teamAbbr: rec.team_abbr || resolveAbbr(teamId) || (rec.team_side === 'away' ? game.away_team_abbr : game.home_team_abbr) || '',
      playerId: rec.player_id ?? undefined,
      photoUrl: rec.photo_url ?? undefined,
      line: value != null ? `${value.toFixed(1)} ${stat}` : stat,
      confidencePct: numeric(rec.confidence_pct),
      gameId,
      homeTeamId: homeId,
      awayTeamId: awayId,
    })
  }
  rows.sort((a, b) => (b.confidencePct ?? 0) - (a.confidencePct ?? 0) || a.playerName.localeCompare(b.playerName))
  return rows.slice(0, limit)
}

/** Game rows from /predict/slate. Totals only when the model actually projected both sides. */
export function gameRowsFromSlate(
  slate: SlatePredictionResponse | null | undefined,
  fallbackGames: UpcomingGame[] = [],
  limit = 6,
): GameFeedRow[] {
  const fromSlate = (slate?.games || []).map((game) => {
    const homeAbbr = resolveAbbr(game.home_team_abbr || game.home_team_id) || String(game.home_team_abbr || '')
    const awayAbbr = resolveAbbr(game.away_team_abbr || game.away_team_id) || String(game.away_team_abbr || '')
    const homePts = numeric(game.projection_summary?.home_points)
    const awayPts = numeric(game.projection_summary?.away_points)
    const hasTotal = homePts != null && awayPts != null
    const homeWin = numeric(game.home_win_probability)
    const awayWin = numeric(game.away_win_probability)
    let moneylineAbbr: string | undefined
    if (homeWin != null && awayWin != null) {
      moneylineAbbr = homeWin >= awayWin ? homeAbbr : awayAbbr
    }
    const row: GameFeedRow = {
      gameId: String(game.game_id),
      homeTeamId: game.home_team_id,
      awayTeamId: game.away_team_id,
      homeAbbr,
      awayAbbr,
      homeWinProbability: homeWin,
      awayWinProbability: awayWin,
      homeFairMoneyline: game.home_fair_moneyline ?? null,
      awayFairMoneyline: game.away_fair_moneyline ?? null,
      moneylineAbbr,
    }
    if (hasTotal) {
      row.homePoints = homePts
      row.awayPoints = awayPts
      row.projectedTotal = Math.round((homePts + awayPts) * 10) / 10
    }
    return row
  })
  if (fromSlate.length) return fromSlate.slice(0, limit)

  // If the batch feed is down, list slate games with no invented totals or odds.
  return fallbackGames.slice(0, limit).map((game) => ({
    gameId: String(game.game_id),
    homeTeamId: game.home_team_id,
    awayTeamId: game.away_team_id,
    homeAbbr: resolveAbbr(game.home_team_abbr || game.home_team_id) || String(game.home_team_abbr || ''),
    awayAbbr: resolveAbbr(game.away_team_abbr || game.away_team_id) || String(game.away_team_abbr || ''),
  }))
}
