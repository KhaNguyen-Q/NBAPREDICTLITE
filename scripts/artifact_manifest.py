"""
Artifact file lists shared by the serve bundle export and the R2 publish/pull channels.

Paths are relative to the repo root. config/*.json is baked into the image, not published to R2.
"""
from __future__ import annotations


DATA_FILES = [
    # build_features inputs: CI rebuilds from the R2 copy, not the stale git one.
    "data/raw/games_raw.csv",
    "data/raw/odds_raw.csv",
    "data/raw/upcoming_games.csv",
    "data/raw/injuries_latest.csv",
    "data/raw/injuries_raw.csv",
    "data/raw/players_raw.csv",
    "data/raw/player_game_logs_raw.csv",
    "data/raw/schedule_source_status.json",
    # "Latest News" snapshot written by scripts/fetch_news.py.
    "data/raw/news_latest.json",
    "data/raw/pipeline_status_latest.json",
    "data/processed/upcoming_inference_features.csv",
    "data/processed/games_with_features.csv",
    "reports/monitoring_report.json",
    # Appended by generate_monitoring_report on every run.
    "reports/monitoring_daily_summary.csv",
    "reports/prediction_quality_report.json",
]

TEAM_MODEL_FILES = [
    "models/logistic_baseline.pkl",
    "models/xgb_tree_model.pkl",
    "models/champion_team_model.pkl",
]

MODEL_FILES = TEAM_MODEL_FILES + [
    "models/champion_team_model_meta.json",
    # Slim HistGBM two-stage player model (~0.4MB); enable with LOAD_PLAYER_MODEL=1.
    "models/player_projection_model.pkl",
    "models/tree_probability_calibration.json",
]

CONFIG_FILES = [
    "config/nba_teams.json",
    "config/team_locations.json",
]

REQUIRED_DATA_FILES = [
    "data/raw/upcoming_games.csv",
    "data/processed/upcoming_inference_features.csv",
]

CHANNEL_FILES = {
    "data": DATA_FILES,
    "models": MODEL_FILES,
}


def missing_required(channel: str, present: set[str]) -> list[str]:
    """Return the required paths (or a description of the requirement) not satisfied by `present`."""
    if channel == "data":
        return [path for path in REQUIRED_DATA_FILES if path not in present]
    if channel == "models":
        if any(path in present for path in TEAM_MODEL_FILES):
            return []
        return [f"one of {', '.join(TEAM_MODEL_FILES)}"]
    raise ValueError(f"Unknown channel: {channel}")
