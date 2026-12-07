export type ModelChoice = 'baseline' | 'tree' | 'champion'

export interface ModelCatalogEntry {
  id: ModelChoice
  model_name?: string | null
  label: string
  calibration?: string | null
  trained_at?: string | null
  /** Set when this entry is the very same trained model as another entry (e.g. baseline won the champion slot). */
  same_as?: ModelChoice | null
}

export interface ModelCatalog {
  default?: string | null
  models: ModelCatalogEntry[]
}

export interface UpcomingGame {
  game_id: string
  /** Schedule date as stored upstream. ESPN rows use the UTC date of tip-off. */
  game_date: string
  /** Tip-off as an ISO UTC timestamp when the schedule has one (preferred for "today"). */
  start_time?: string | null
  home_team_id: number
  away_team_id: number
  home_team_abbr?: string | null
  away_team_abbr?: string | null
}

export interface UpcomingGamesResponse {
  games: UpcomingGame[]
}

export type LiveGameStatus = 'live' | 'final' | 'scheduled'

export interface LiveGameSide {
  team_id?: number | null
  abbrev?: string | null
  name?: string | null
  score?: number | null
}

export interface LiveGame {
  espn_event_id?: string
  game_id: string
  prediction_game_id?: string | null
  game_date?: string | null
  start_time?: string | null
  status: LiveGameStatus | string
  status_detail?: string | null
  period?: number | null
  clock?: string | null
  home_score?: number | null
  away_score?: number | null
  home_team_id?: number | null
  away_team_id?: number | null
  home_team_abbr?: string | null
  away_team_abbr?: string | null
  home?: LiveGameSide
  away?: LiveGameSide
}

export interface LiveGamesResponse {
  provider?: string
  cache_ttl_seconds?: number
  polled_at?: string
  date?: string | null
  games: LiveGame[]
  count?: number
  live_count?: number
}

export interface LiveBoxTeamBlock {
  team?: {
    team_id?: number | null
    abbrev?: string | null
    name?: string | null
    logo_url?: string | null
  } | null
  players?: PlayerProjection[]
  totals?: Record<string, unknown>
}

export interface LiveBoxscoreResponse {
  provider?: string
  cache_ttl_seconds?: number
  polled_at?: string
  espn_event_id?: string
  status?: string
  status_detail?: string | null
  home: LiveBoxTeamBlock
  away: LiveBoxTeamBlock
}

export interface StandingTeam {
  abbrev: string
  name: string
  w: number
  l: number
  pct: number
  gb: number
  conference?: string
  team_id?: number | null
  logo_url?: string | null
  seed?: number | null
}

export interface StandingsResponse {
  conference: string
  provider?: string
  cache_ttl_seconds?: number
  teams: StandingTeam[]
  count?: number
}

export interface PlayerPhotoResponse {
  player_id: number
  player_name?: string | null
  photo_url: string
  provider?: string
  source?: string
}

export interface TeamPredictionRequest {
  home_team_id: number
  away_team_id: number
  game_id?: string | null
  model?: ModelChoice
  include_player_projection?: boolean
  include_headlines?: boolean
  /** false on the fast probability-only request so one page view logs one prediction. */
  log_prediction?: boolean
}

export interface ProbabilityReport {
  model: string
  home_win_probability: number
  away_win_probability: number
  home_fair_moneyline?: number | string
  away_fair_moneyline?: number | string
  home_win_ci_low?: number | null
  home_win_ci_high?: number | null
  model_spread_std?: number | null
  calculation_note?: string
  /** 'single_game_model' (one calibrated home-win probability) or 'normalized_team_models' (legacy). */
  model_label?: string
  interval_method?: 'logit_se_per_game' | 'legacy_default' | string
  interval_level?: number
  interval_components?: Record<string, number>
  probability_method?: 'single_game_model' | 'normalized_team_models' | string
  calibration?: { method?: string | null; split?: unknown; [key: string]: unknown } | null
}

export interface ExplainFeature {
  feature: string
  impact_pct?: number
  direction?: string
  contribution?: number
  [key: string]: unknown
}

export interface ExplainBlock {
  available?: boolean
  detail?: string
  method?: string
  probability_from_explanation?: number
  top_features?: ExplainFeature[]
}

export interface PlayerProjection {
  player_id?: number | null
  player_name?: string
  photo_url?: string | null
  projection_source?: string
  availability?: string
  injury_status?: string
  projected_minutes?: number
  projected_minutes_ci_low?: number
  projected_minutes_ci_high?: number
  projected_points?: number
  projected_points_ci_low?: number
  projected_points_ci_high?: number
  projected_rebounds?: number
  projected_rebounds_ci_low?: number
  projected_rebounds_ci_high?: number
  projected_assists?: number
  projected_assists_ci_low?: number
  projected_assists_ci_high?: number
  [key: string]: unknown
}

export interface TeamProjectionBlock {
  players?: PlayerProjection[]
  /** Team-level totals for H2H (shooting + counting stats). */
  totals?: Record<string, unknown>
  projection_method?: string
  /** API may return a string or a nested object (e.g. absence_redistribution). */
  context_adjustment?: string | Record<string, unknown>
  coverage_note?: string
  /** player_model | degraded_heuristic | degraded (failed consistency checks) | unavailable | pending | error */
  projection_status?: string
  /** Names of the consistency checks the projected stat line failed (status is then `degraded`). */
  invariant_violations?: string[]
}

export interface ConfidenceDriver {
  factor?: string | Record<string, unknown>
  impact?: string | Record<string, unknown>
  detail?: string | Record<string, unknown>
}

export interface TopRecommendation {
  player_id?: number | null
  player_name?: string
  photo_url?: string | null
  stat?: string
  projected_value?: number | string
  confidence_pct?: number
  reason?: string
  team_side?: string
  team_id?: number | null
  team_abbr?: string | null
  game_id?: string
  home_team_id?: number
  away_team_id?: number
}

export interface Headline {
  title?: string
  url?: string
  source?: string
  quote?: string
  published_at?: string
}

export interface Advisory {
  narrative?: string
  top_recommendation?: TopRecommendation | null
  recent_headlines?: Headline[]
  confidence_drivers?: ConfidenceDriver[]
}

export interface FeatureSnapshotSide {
  pts_last10?: number
  reb_last10?: number
  ast_last10?: number
  rest_days?: number
  injury_impact?: number
  fatigue_index?: number
}

export interface TeamPredictionResponse {
  game: {
    home_team_id: number
    away_team_id: number
    game_id: string
    home_team_name?: string
    away_team_name?: string
    game_date?: string
    feature_as_of_date?: string | null
    home_last_game_date?: string | null
    away_last_game_date?: string | null
    source?: string
  }
  probability_report: ProbabilityReport
  explainability?: {
    home?: ExplainBlock
    away?: ExplainBlock
  }
  feature_snapshot?: {
    home?: FeatureSnapshotSide
    away?: FeatureSnapshotSide
  }
  projected_player_performance?: {
    home?: TeamProjectionBlock
    away?: TeamProjectionBlock
  }
  /**
   * ready | pending (server time budget hit; retry shortly) | error |
   * degraded (a projected team stat line failed consistency checks). Absent on older APIs.
   */
  projection_status?: 'ready' | 'pending' | 'error' | 'degraded'
  /** Roster freshness: database = monthly ESPN sync; csv_snapshot = bundled file of unknown age. */
  roster?: {
    roster_source?: 'database' | 'csv_snapshot' | 'missing'
    roster_as_of_utc?: string | null
    roster_age_days?: number | null
    roster_is_stale?: boolean
    roster_status?: 'fresh' | 'stale'
  }
  roster_as_of_utc?: string | null
  roster_status?: 'fresh' | 'stale'
  /** Projected score split; the margin follows the win probability by construction. */
  projection_summary?: {
    home_points?: number
    away_points?: number
    projected_margin?: number
    margin_basis?: string
    margin_consistent_with_win_probability?: boolean
  }
  advisory?: Advisory
  data_quality?: {
    alerts?: {
      overall_status?: string
      items?: Array<Record<string, unknown>>
    }
  }
}
