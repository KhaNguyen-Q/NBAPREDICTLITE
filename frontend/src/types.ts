export type ModelChoice = 'baseline' | 'tree' | 'champion'

export interface UpcomingGame {
  game_id: string
  game_date: string
  home_team_id: number
  away_team_id: number
  home_team_abbr?: string | null
  away_team_abbr?: string | null
}

export interface UpcomingGamesResponse {
  games: UpcomingGame[]
}

export interface TeamPredictionRequest {
  home_team_id: number
  away_team_id: number
  game_id?: string | null
  model?: ModelChoice
  include_player_projection?: boolean
  include_headlines?: boolean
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
  player_name?: string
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
  projection_method?: string
  /** API may return a string or a nested object (e.g. absence_redistribution). */
  context_adjustment?: string | Record<string, unknown>
  coverage_note?: string
}

export interface ConfidenceDriver {
  factor?: string | Record<string, unknown>
  impact?: string | Record<string, unknown>
  detail?: string | Record<string, unknown>
}

export interface TopRecommendation {
  player_name?: string
  stat?: string
  projected_value?: number | string
  confidence_pct?: number
  reason?: string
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
    feature_as_of_date?: string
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
  advisory?: Advisory
  data_quality?: {
    alerts?: {
      overall_status?: string
      items?: Array<Record<string, unknown>>
    }
  }
}
