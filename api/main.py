import asyncio
import logging
import math
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, wait as futures_wait
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, Optional
import re
import html
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus
from email.utils import parsedate_to_datetime

import joblib
import numpy as np
import pandas as pd
import requests
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
try:
    import xgboost as xgb
except Exception:
    xgb = None

from scripts.team_utils import find_team_profile
from api.services.artifact_sync import ArtifactSync, is_enabled as artifact_sync_enabled
from api.services.live_boxscore import get_live_boxscore
from api.services.live_scores import get_live_games
from api.services import prediction_store
from api.services.player_photos import attach_photo_url, resolve_player_photo
from api.services.standings import get_standings
from api.services.ttl_cache import CACHE
from api.services import frame_cache
from api.services import projection_math
from api.services import game_model
from api.services import roster_store
from api.services.access import can_see_diagnostics, enforce_predict_rate_limit, require_diagnostics
from api.services.frame_cache import read_csv_cached

def _api_docs_enabled() -> bool:
    # Swagger / ReDoc / OpenAPI are off on the web serving profile (Render) unless
    # API_DOCS_ENABLED=1; local runs keep them.
    flag = os.environ.get("API_DOCS_ENABLED", "").strip().lower()
    if flag in {"1", "true", "yes"}:
        return True
    if flag in {"0", "false", "no"}:
        return False
    return os.environ.get("SERVE_PROFILE", "full").strip().lower() != "web"


_DOCS_ENABLED = _api_docs_enabled()
app = FastAPI(
    title='Court Oracle API',
    description='NBA win-probability slate, player projections and explainability behind Court Oracle.',
    version='0.1.0',
    docs_url='/docs' if _DOCS_ENABLED else None,
    redoc_url='/redoc' if _DOCS_ENABLED else None,
    openapi_url='/openapi.json' if _DOCS_ENABLED else None,
)

_DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173,"
    "http://127.0.0.1:5173"
)
_cors_origins = [
    origin.strip()
    for origin in os.environ.get("CORS_ORIGINS", _DEFAULT_CORS_ORIGINS).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Browser max-age per read-only GET route, kept at or below the server-side TTL caches so a
# browser never holds data longer than the API would. Every request served from the browser
# cache is one less request waking a spun-down free Render instance.
_CACHE_RULES = (
    (re.compile(r'^/upcoming-games$'), 'public, max-age=300, stale-while-revalidate=3600'),
    (re.compile(r'^/models$'), 'public, max-age=300, stale-while-revalidate=3600'),
    (re.compile(r'^/predict/slate$'), 'public, max-age=60, stale-while-revalidate=300'),
    (re.compile(r'^/standings$'), 'public, max-age=600, stale-while-revalidate=3600'),
    (re.compile(r'^/news$'), 'public, max-age=300, stale-while-revalidate=3600'),
    (re.compile(r'^/games/live$'), 'public, max-age=60, stale-while-revalidate=60'),
    (re.compile(r'^/games/live/[^/]+/boxscore$'), 'public, max-age=30, stale-while-revalidate=30'),
    (re.compile(r'^/players/\d+/photo$'), 'public, max-age=86400, stale-while-revalidate=604800'),
    (re.compile(r'^/health$'), 'no-store'),
)


@app.middleware('http')
async def _cache_control(request: Request, call_next):
    response = await call_next(request)
    if request.method in ('GET', 'HEAD') and 'cache-control' not in response.headers:
        path = request.url.path
        for pattern, value in _CACHE_RULES:
            if pattern.match(path):
                response.headers['Cache-Control'] = value if response.status_code == 200 else 'no-store'
                break
    return response

MODEL_PATH = os.path.join('models', 'logistic_baseline.pkl')
TREE_MODEL_PATH = os.path.join('models', 'xgb_tree_model.pkl')
PLAYER_MODEL_PATH = os.path.join('models', 'player_projection_model.pkl')
PROCESSED_DATA_PATH = os.path.join('data', 'processed', 'games_with_features.csv')
PLAYER_LOGS_PATH = os.path.join('data', 'raw', 'player_game_logs_raw.csv')
PLAYERS_RAW_PATH = os.path.join('data', 'raw', 'players_raw.csv')
INJURIES_RAW_PATH = os.path.join('data', 'raw', 'injuries_raw.csv')
INJURIES_LATEST_PATH = os.path.join('data', 'raw', 'injuries_latest.csv')
UPCOMING_GAMES_PATH = os.path.join('data', 'raw', 'upcoming_games.csv')
INFERENCE_FEATURES_PATH = os.path.join('data', 'processed', 'upcoming_inference_features.csv')
MONITORING_REPORT_PATH = os.path.join('reports', 'monitoring_report.json')
PREDICTION_LOG_DB_CACHE_SECONDS = float(os.environ.get("PREDICTION_LOG_DB_CACHE_SECONDS", "60"))
PREDICTION_QUALITY_REPORT_PATH = os.path.join('reports', 'prediction_quality_report.json')
CHAMPION_MODEL_PATH = os.path.join('models', 'champion_team_model.pkl')
TREE_CALIBRATION_PATH = os.path.join('models', 'tree_probability_calibration.json')
SCHEDULE_SOURCE_STATUS_PATH = os.path.join('data', 'raw', 'schedule_source_status.json')
PIPELINE_STATUS_PATH = os.path.join('data', 'raw', 'pipeline_status_latest.json')
AVAILABILITY_STALE_HOURS = float(os.environ.get("AVAILABILITY_STALE_HOURS", "12"))
STRICT_STARTUP_CHECKS = os.environ.get("STRICT_STARTUP_CHECKS", "1").strip().lower() in {"1", "true", "yes"}
REFRESH_SCHEDULE_ON_STARTUP = os.environ.get("REFRESH_SCHEDULE_ON_STARTUP", "1").strip().lower() in {"1", "true", "yes"}
STARTUP_SCHEDULE_DAYS = max(1, int(os.environ.get("STARTUP_SCHEDULE_DAYS", "14")))
# Slim HistGBM player artifact (~0.4MB). Default ON when the file exists so
# projections are never silent equal-split placeholders. Set LOAD_PLAYER_MODEL=0 to force off.
_LOAD_PLAYER_ENV = os.environ.get("LOAD_PLAYER_MODEL", "").strip().lower()


def _resolve_load_player_model() -> bool:
    if _LOAD_PLAYER_ENV in {"0", "false", "no"}:
        return False
    if _LOAD_PLAYER_ENV in {"1", "true", "yes"}:
        return True
    return os.path.exists(PLAYER_MODEL_PATH)


LOAD_PLAYER_MODEL = _resolve_load_player_model()
SERVE_PROFILE = os.environ.get("SERVE_PROFILE", "full").strip().lower()  # full | web
TEAM_CONFIDENCE_Z = float(os.environ.get("TEAM_CONFIDENCE_Z", "1.28"))
PLAYER_CONFIDENCE_Z = float(os.environ.get("PLAYER_CONFIDENCE_Z", "1.28"))
NEWS_MAX_AGE_DAYS = int(os.environ.get("NEWS_MAX_AGE_DAYS", "3"))
PLAYER_MINUTES_TARGET = float(os.environ.get("PLAYER_MINUTES_TARGET", "240"))
PLAYER_MINUTES_CAP = float(os.environ.get("PLAYER_MINUTES_CAP", "42"))
# Prefer player projections whenever the model (or form heuristic) can serve them.
_DEFAULT_INCLUDE_PLAYER_PROJECTION = True

baseline_model = None
tree_model = None
champion_model = None
player_projection_artifact = None
tree_probability_temperature = None
DEFAULT_TEAM_MODEL = "baseline"

# Prefer champion when present (matches frontend defaultModel); override with DEFAULT_TEAM_MODEL.
_DEFAULT_TEAM_MODEL_ENV = os.environ.get("DEFAULT_TEAM_MODEL", "").strip().lower()


def _load_pickle(path):
    if not os.path.exists(path):
        return None
    try:
        return joblib.load(path)
    except Exception:
        return None


def _load_tree_temperature():
    if not os.path.exists(TREE_CALIBRATION_PATH):
        return None
    try:
        with open(TREE_CALIBRATION_PATH, "r", encoding="utf-8") as cal_fh:
            cal = json.load(cal_fh)
        temperature = float(cal.get("temperature", 0) or 0)
    except Exception:
        return None
    return temperature if temperature > 0 else None


TEAM_MODEL_LOGGER = logging.getLogger("court_line.team_models")
_LEGACY_IDENTIFIER_COLUMNS = ('GAME_ID', 'SEASON_ID', 'TEAM_ID', 'HOME_TEAM', 'AWAY_TEAM')


def _checked_team_model(name: str, model):
    """Serve-time leakage guard: a game model whose features fail the guard is not served at all."""
    if model is None:
        return None
    if game_model.is_game_model(model):
        problems = game_model.leakage_problems(model.get('feature_columns') or [])
        if problems:
            TEAM_MODEL_LOGGER.error("team model %s refused: leaky features %s", name, problems)
            return None
        TEAM_MODEL_LOGGER.warning(
            "team model %s: %s (%s), %d features, leakage guard passed",
            name, model.get('model_name'), game_model.ARTIFACT_KIND, len(model.get('feature_columns') or []),
        )
        return model
    names, _ = _estimator_feature_names(model)
    leaked = [n for n in names if n in _LEGACY_IDENTIFIER_COLUMNS]
    TEAM_MODEL_LOGGER.warning(
        "team model %s is a legacy team-row model (%d features%s); identifier inputs are neutralized until a retrain",
        name, len(names), f", identifiers: {leaked}" if leaked else "",
    )
    return model


def _load_models():
    """(Re)load model artifacts from disk into the module globals read by request handlers."""
    global baseline_model, tree_model, champion_model, player_projection_artifact
    global tree_probability_temperature, LOAD_PLAYER_MODEL, DEFAULT_TEAM_MODEL

    LOAD_PLAYER_MODEL = _resolve_load_player_model()
    baseline_model = _load_pickle(MODEL_PATH)
    tree_model = _load_pickle(TREE_MODEL_PATH)
    champion_model = _load_pickle(CHAMPION_MODEL_PATH)
    player_projection_artifact = _load_pickle(PLAYER_MODEL_PATH) if LOAD_PLAYER_MODEL else None
    tree_probability_temperature = _load_tree_temperature()
    baseline_model = _checked_team_model('baseline', baseline_model)
    tree_model = _checked_team_model('tree', tree_model)
    champion_model = _checked_team_model('champion', champion_model)

    if _DEFAULT_TEAM_MODEL_ENV in {"baseline", "tree", "champion"}:
        DEFAULT_TEAM_MODEL = _DEFAULT_TEAM_MODEL_ENV
    elif champion_model is not None:
        DEFAULT_TEAM_MODEL = "champion"
    elif baseline_model is not None:
        DEFAULT_TEAM_MODEL = "baseline"
    elif tree_model is not None:
        DEFAULT_TEAM_MODEL = "tree"
    else:
        DEFAULT_TEAM_MODEL = "baseline"


_load_models()


class PredictionRequest(BaseModel):
    features: Dict[str, float]
    model: Optional[str] = None


class TeamPredictionRequest(BaseModel):
    home_team_id: int
    away_team_id: int
    game_id: Optional[str] = None
    model: Optional[str] = None
    include_player_projection: bool = _DEFAULT_INCLUDE_PLAYER_PROJECTION
    include_headlines: bool = True
    # The web client asks for a fast probability-only response first, then the full payload.
    # Only the full request is logged so one page view still writes one prediction-log row.
    log_prediction: bool = True


def _unwrap_estimator(model):
    """Champion (and other registry) artifacts may be dicts wrapping the estimator."""
    if isinstance(model, dict):
        inner = model.get('model')
        feature_columns = model.get('feature_columns')
        if inner is not None:
            return inner, feature_columns
    return model, None


def _estimator_feature_names(model):
    estimator, artifact_features = _unwrap_estimator(model)
    if estimator is not None and hasattr(estimator, 'feature_names_in_'):
        try:
            names = estimator.feature_names_in_.tolist()
            if names:
                return names, estimator
        except Exception:
            pass
    if artifact_features:
        return list(artifact_features), estimator if estimator is not None else model
    return [], estimator if estimator is not None else model


def _resolve_model(model_name: str):
    model_choice = (model_name or DEFAULT_TEAM_MODEL or 'baseline').lower()
    if model_choice == 'tree':
        model = tree_model
    elif model_choice == 'champion':
        model = champion_model
    else:
        model = baseline_model
        model_choice = 'baseline'
    if model is None:
        raise HTTPException(status_code=503, detail='Requested model is not available')
    return model_choice, model


def _apply_tree_temperature(probability: float) -> float:
    """Soft-calibrate XGB probabilities when models/tree_probability_calibration.json is present."""
    if tree_probability_temperature is None:
        return float(probability)
    eps = 1e-6
    p = min(max(float(probability), eps), 1.0 - eps)
    logit = float(np.log(p / (1.0 - p)))
    z = logit / float(tree_probability_temperature)
    return float(1.0 / (1.0 + np.exp(-z)))


def _predict_from_features(model_name: str, features: Dict[str, float]):
    model_choice, model = _resolve_model(model_name)
    feature_names, estimator = _estimator_feature_names(model)
    if feature_names:
        missing = [name for name in feature_names if name not in features]
        if missing:
            raise HTTPException(status_code=400, detail=f'Missing features: {missing}')
        X = pd.DataFrame([{name: _safe_float(features[name], default=0.0) for name in feature_names}], columns=feature_names)
        probability = float(estimator.predict_proba(X)[0][1])
    else:
        feature_vector = [float(value) for value in features.values()]
        probability = float(estimator.predict_proba([feature_vector])[0][1])
    if model_choice == 'tree':
        probability = _apply_tree_temperature(probability)
    prediction = int(probability >= 0.5)
    return {
        'model': model_choice,
        'probability': probability,
        'prediction': prediction,
    }


def _safe_float(value, default=0.0):
    try:
        if pd.isna(value):
            return float(default)
    except Exception:
        pass
    try:
        return float(value)
    except Exception:
        return float(default)


def _normalize_player_name(name: str):
    if not isinstance(name, str):
        return ""
    text = name.strip().lower()
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if "," in name:
        # convert "last, first" -> "first last" for roster formats
        parts = [p.strip().lower() for p in name.split(",") if p.strip()]
        if len(parts) >= 2:
            text = re.sub(r"[^\w\s]", " ", f"{parts[1]} {parts[0]}")
            text = re.sub(r"\s+", " ", text).strip()
    return text


def _parse_date_only(value):
    if value is None:
        return None
    ts = pd.to_datetime(value, errors='coerce')
    if pd.isna(ts):
        return None
    try:
        return ts.date()
    except Exception:
        return None


def _is_player_out_for_game(injury_status: str, injury_return_date, game_date, severity: float = 0.0, is_unavailable: bool = False):
    status = str(injury_status or "").strip().lower()
    game_dt = _parse_date_only(game_date)
    return_dt = _parse_date_only(injury_return_date)
    status_out = any(
        token in status for token in
        ["out", "inactive", "suspended", "doubtful", "out for season", "ruled out", "will not play", "not expected to play"]
    )
    return_after_game = (return_dt is not None and game_dt is not None and return_dt > game_dt)
    severe_out = float(severity or 0.0) >= 2.0
    return bool(is_unavailable) or status_out or return_after_game or severe_out


def _load_injuries_projection_frame():
    source = INJURIES_LATEST_PATH if os.path.exists(INJURIES_LATEST_PATH) else INJURIES_RAW_PATH
    if not os.path.exists(source):
        return pd.DataFrame()
    try:
        injuries = read_csv_cached(source)
    except Exception:
        return pd.DataFrame()
    if injuries.empty:
        return injuries
    if 'TEAM_ID' in injuries.columns:
        injuries['TEAM_ID'] = pd.to_numeric(injuries['TEAM_ID'], errors='coerce')
    if 'PLAYER_ID' in injuries.columns:
        injuries['PLAYER_ID'] = pd.to_numeric(injuries['PLAYER_ID'], errors='coerce')
    if 'GAME_DATE' in injuries.columns:
        injuries['GAME_DATE'] = _utc_naive(injuries.get('GAME_DATE'))
    if 'INJURY_RETURN_DATE' in injuries.columns:
        injuries['INJURY_RETURN_DATE'] = _utc_naive(injuries.get('INJURY_RETURN_DATE'))
    if 'INJURY_SEVERITY' in injuries.columns:
        injuries['INJURY_SEVERITY'] = pd.to_numeric(injuries.get('INJURY_SEVERITY'), errors='coerce').fillna(0.0)
    if 'IS_UNAVAILABLE' in injuries.columns:
        injuries['IS_UNAVAILABLE'] = injuries['IS_UNAVAILABLE'].astype(str).str.lower().isin(['1', 'true', 'yes'])
    else:
        injuries['IS_UNAVAILABLE'] = False
    return injuries


def _utc_naive(series):
    return pd.to_datetime(series, errors='coerce', utc=True).dt.tz_convert(None)


def _american_price_from_probability(probability: float):
    p = max(min(float(probability), 0.999), 0.001)
    if p >= 0.5:
        return int(round(-(100 * p / (1 - p))))
    return int(round((100 * (1 - p) / p)))


def _team_name_from_id(team_id: int, fallback: str):
    profile = find_team_profile(team_id=int(team_id))
    if profile and profile.get('name'):
        return str(profile['name'])
    return fallback


def _load_processed_df():
    if not os.path.exists(PROCESSED_DATA_PATH):
        raise HTTPException(status_code=404, detail='Processed dataset not found')
    df = read_csv_cached(PROCESSED_DATA_PATH)
    if df.empty:
        raise HTTPException(status_code=404, detail='Processed dataset is empty')
    if 'TEAM_ID' not in df.columns:
        raise HTTPException(status_code=500, detail='Processed dataset missing TEAM_ID')
    if 'GAME_DATE' in df.columns:
        df['GAME_DATE_SORT'] = pd.to_datetime(df['GAME_DATE'], errors='coerce')
    else:
        df['GAME_DATE_SORT'] = pd.NaT
    return df


def _load_upcoming_games_df():
    if not os.path.exists(UPCOMING_GAMES_PATH):
        raise HTTPException(
            status_code=503,
            detail='upcoming_games.csv not found. Run scripts/fetch_schedule.py or scripts/update_pipeline.py first.'
        )
    upcoming = pd.read_csv(UPCOMING_GAMES_PATH)
    if upcoming.empty:
        raise HTTPException(status_code=503, detail='upcoming_games.csv is empty.')
    required = {'GAME_ID', 'GAME_DATE', 'HOME_TEAM_ID', 'AWAY_TEAM_ID'}
    missing = [c for c in required if c not in upcoming.columns]
    if missing:
        raise HTTPException(status_code=500, detail=f'upcoming_games.csv missing columns: {missing}')
    upcoming['GAME_DATE'] = pd.to_datetime(upcoming['GAME_DATE'], errors='coerce')
    upcoming['HOME_TEAM_ID'] = pd.to_numeric(upcoming['HOME_TEAM_ID'], errors='coerce')
    upcoming['AWAY_TEAM_ID'] = pd.to_numeric(upcoming['AWAY_TEAM_ID'], errors='coerce')
    upcoming = upcoming.dropna(subset=['GAME_DATE', 'HOME_TEAM_ID', 'AWAY_TEAM_ID']).copy()
    if upcoming.empty:
        raise HTTPException(status_code=503, detail='No valid upcoming rows in upcoming_games.csv')
    upcoming['HOME_TEAM_ID'] = upcoming['HOME_TEAM_ID'].astype(int)
    upcoming['AWAY_TEAM_ID'] = upcoming['AWAY_TEAM_ID'].astype(int)
    upcoming['GAME_DATE_ONLY'] = upcoming['GAME_DATE'].dt.date
    today_utc = datetime.now(timezone.utc).date()
    upcoming = upcoming[upcoming['GAME_DATE_ONLY'] >= today_utc]
    if upcoming.empty:
        raise HTTPException(status_code=503, detail='No future upcoming games available.')
    return upcoming


def _resolve_upcoming_match(home_team_id: int, away_team_id: int, game_id: Optional[str] = None):
    upcoming = _load_upcoming_games_df()
    matches = upcoming[
        (upcoming['HOME_TEAM_ID'] == int(home_team_id)) &
        (upcoming['AWAY_TEAM_ID'] == int(away_team_id))
    ].copy()
    if game_id is not None:
        matches = matches[matches['GAME_ID'].astype(str) == str(game_id)]
    if matches.empty:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Requested matchup {home_team_id} vs {away_team_id} is not in upcoming_games.csv. "
                "Predictions are restricted to future scheduled games."
            )
        )
    matches = matches.sort_values('GAME_DATE')
    return matches.iloc[0]


def _load_inference_features_df():
    if not os.path.exists(INFERENCE_FEATURES_PATH):
        return pd.DataFrame()
    try:
        inf = pd.read_csv(INFERENCE_FEATURES_PATH)
    except Exception:
        return pd.DataFrame()
    if inf.empty:
        return pd.DataFrame()
    inf['GAME_ID'] = inf['GAME_ID'].astype(str)
    inf['TEAM_ID'] = pd.to_numeric(inf['TEAM_ID'], errors='coerce')
    inf = inf.dropna(subset=['TEAM_ID'])
    inf['TEAM_ID'] = inf['TEAM_ID'].astype(int)
    return inf


def _utc_iso_or_none(ts) -> Optional[str]:
    """ISO-8601 UTC for a tip-off timestamp; None for date-only (midnight) values."""
    if ts is None or pd.isna(ts):
        return None
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        ts = ts.tz_convert('UTC').tz_localize(None)
    if ts.hour == 0 and ts.minute == 0 and ts.second == 0:
        return None
    return ts.strftime('%Y-%m-%dT%H:%M:%SZ')


def _upcoming_games_payload(limit=50):
    upcoming = _load_upcoming_games_df().sort_values('GAME_DATE').head(limit)
    items = []
    for _, row in upcoming.iterrows():
        tip = pd.to_datetime(row['GAME_DATE'], errors='coerce')
        items.append({
            'game_id': str(row['GAME_ID']),
            'game_date': str(tip.date()),
            # ESPN schedule rows store the UTC tip-off time; date-only rows (NBA CDN) have none.
            # Clients use this to decide "today" in the viewer's zone.
            'start_time': _utc_iso_or_none(tip),
            'home_team_id': int(row['HOME_TEAM_ID']),
            'away_team_id': int(row['AWAY_TEAM_ID']),
            'home_team_abbr': row.get('HOME_TEAM_ABBR'),
            'away_team_abbr': row.get('AWAY_TEAM_ABBR'),
        })
    return items


def _latest_team_row(df: pd.DataFrame, team_id: int):
    team_df = df[df['TEAM_ID'] == team_id].copy()
    if team_df.empty:
        raise HTTPException(status_code=404, detail=f'No processed rows found for team_id={team_id}')
    team_df = team_df.sort_values('GAME_DATE_SORT')
    return team_df.iloc[-1]


def _date_text(value) -> Optional[str]:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    ts = pd.to_datetime(value, errors='coerce')
    return None if pd.isna(ts) else str(ts.date())


def _feature_vintage(home_row, away_row) -> dict:
    """Data vintage of an inference row pair.

    feature_as_of_date is the latest completed game in the data the features were built from, not the
    upcoming game's date (that is GAME_DATE on an inference row). Rows built before FEATURE_AS_OF_DATE
    existed fall back to the later of the two teams' last game dates, or None.
    """
    home_last = _date_text(home_row.get('TEAM_LAST_GAME_DATE'))
    away_last = _date_text(away_row.get('TEAM_LAST_GAME_DATE'))
    as_of = [d for d in (_date_text(home_row.get('FEATURE_AS_OF_DATE')), _date_text(away_row.get('FEATURE_AS_OF_DATE'))) if d]
    if not as_of:
        as_of = [d for d in (home_last, away_last) if d]
    return {
        'feature_as_of_date': max(as_of) if as_of else None,
        'home_last_game_date': home_last,
        'away_last_game_date': away_last,
    }


def _inference_team_row(inference_df: pd.DataFrame, game_id: str, team_id: int):
    if inference_df.empty:
        return None
    rows = inference_df[
        (inference_df['GAME_ID'] == str(game_id)) &
        (inference_df['TEAM_ID'] == int(team_id))
    ]
    if rows.empty:
        return None
    return rows.iloc[0]


def _current_team_injury_impact(team_id: int):
    injuries = _load_injuries_projection_frame()
    if injuries.empty or 'TEAM_ID' not in injuries.columns:
        return 0.0
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    team_inj = injuries[injuries['TEAM_ID'] == team_id].dropna(subset=['GAME_DATE']).copy()
    if team_inj.empty:
        return 0.0
    active_mask = (
        (team_inj['GAME_DATE'] <= now) &
        (team_inj['INJURY_RETURN_DATE'].isna() | (team_inj['INJURY_RETURN_DATE'] >= now))
    )
    return float(team_inj.loc[active_mask, 'INJURY_SEVERITY'].sum())


def _model_features_from_team_row(
    model,
    team_row: pd.Series,
    team_id: int,
    home_team_id: int,
    away_team_id: int,
    is_home: bool
):
    feature_names, _estimator = _estimator_feature_names(model)
    if not feature_names:
        raise HTTPException(status_code=500, detail='Model has no feature names; cannot build team-id prediction payload')

    injury_impact = _current_team_injury_impact(team_id)
    base_features = {}
    for feature in feature_names:
        base_features[feature] = _safe_float(team_row.get(feature, 0.0), default=0.0)

    overrides = {
        'TEAM_ID': float(team_id),
        'HOME': 1.0 if is_home else 0.0,
        'IS_AWAY': 0.0 if is_home else 1.0,
        'BACK_TO_BACK': 1.0 if base_features.get('REST_DAYS', 2.0) <= 1.0 else 0.0,
        'ADULT_ENTERTAINMENT_INDEX': 0.0 if is_home else base_features.get('ADULT_ENTERTAINMENT_INDEX', 5.0),
        'TRAVEL_DISTANCE': 0.0 if is_home else base_features.get('TRAVEL_DISTANCE', 0.0),
        'TIMEZONE_SHIFT': 0.0 if is_home else base_features.get('TIMEZONE_SHIFT', 0.0),
        'INJURY_IMPACT': injury_impact,
        'HOME_TEAM': float(home_team_id),
        'AWAY_TEAM': float(away_team_id),
    }
    for key, value in overrides.items():
        if key in base_features:
            base_features[key] = float(value)

    # Identifier columns leaked into the saved models. Their serve-time values (ESPN game ids,
    # a stale season id) are far outside the training range, so pin them to a neutral value
    # until the models are retrained without them.
    for key, value in _neutral_identifier_values(model).items():
        if key in base_features:
            base_features[key] = value

    return base_features


IDENTIFIER_FEATURES = ('GAME_ID', 'SEASON_ID')
_NEUTRAL_IDENTIFIER_CACHE: Dict[int, Dict[str, float]] = {}


def _neutral_identifier_values(model) -> Dict[str, float]:
    """Per-feature neutral value for identifier features a model was (wrongly) trained on.

    A StandardScaler's training mean makes the scaled input exactly 0 for linear models;
    otherwise the training-data median is used.
    """
    cached = _NEUTRAL_IDENTIFIER_CACHE.get(id(model))
    if cached is not None:
        return cached
    feature_names, estimator = _estimator_feature_names(model)
    present = [name for name in IDENTIFIER_FEATURES if name in feature_names]
    values: Dict[str, float] = {}
    if present:
        scaler = getattr(estimator, 'named_steps', {}).get('scaler') if hasattr(estimator, 'named_steps') else None
        means = getattr(scaler, 'mean_', None)
        train_df = None
        for name in present:
            value = None
            if means is not None and len(means) == len(feature_names):
                value = float(means[feature_names.index(name)])
            if value is None or not np.isfinite(value):
                if train_df is None:
                    try:
                        train_df = read_csv_cached(PROCESSED_DATA_PATH) if os.path.exists(PROCESSED_DATA_PATH) else pd.DataFrame()
                    except Exception:
                        train_df = pd.DataFrame()
                if name in train_df.columns:
                    series = pd.to_numeric(train_df[name], errors='coerce').dropna()
                    if not series.empty:
                        value = float(series.median())
            if value is not None and np.isfinite(value):
                values[name] = value
    _NEUTRAL_IDENTIFIER_CACHE[id(model)] = values
    return values


def _recent_player_form_lookup(team_id: int) -> Dict[int, Dict[str, float]]:
    """Per-player last-10 means from game logs (never a uniform roster split)."""
    if not os.path.exists(PLAYER_LOGS_PATH):
        return {}
    try:
        logs = read_csv_cached(PLAYER_LOGS_PATH)
    except Exception:
        return {}
    if logs.empty or 'PLAYER_ID' not in logs.columns:
        return {}
    work = logs.copy()
    work['PLAYER_ID'] = pd.to_numeric(work['PLAYER_ID'], errors='coerce')
    if 'TEAM_ID' in work.columns:
        work['TEAM_ID'] = pd.to_numeric(work['TEAM_ID'], errors='coerce')
        team_logs = work[work['TEAM_ID'] == int(team_id)]
        if not team_logs.empty:
            work = team_logs
    work = work.dropna(subset=['PLAYER_ID']).copy()
    if work.empty:
        return {}
    if 'GAME_DATE' in work.columns:
        work['GAME_DATE'] = pd.to_datetime(work['GAME_DATE'], errors='coerce')
        work = work.sort_values(['PLAYER_ID', 'GAME_DATE'])
    out: Dict[int, Dict[str, float]] = {}
    for pid, grp in work.groupby('PLAYER_ID'):
        tail = grp.tail(10)
        mins = pd.to_numeric(tail.get('MIN'), errors='coerce')
        pts = pd.to_numeric(tail.get('PTS'), errors='coerce')
        reb = pd.to_numeric(tail.get('REB'), errors='coerce')
        ast = pd.to_numeric(tail.get('AST'), errors='coerce')
        out[int(pid)] = {
            'min_last10': float(mins.mean()) if mins.notna().any() else 0.0,
            'pts_last10': float(pts.mean()) if pts.notna().any() else 0.0,
            'reb_last10': float(reb.mean()) if reb.notna().any() else 0.0,
            'ast_last10': float(ast.mean()) if ast.notna().any() else 0.0,
            'games_count': int(len(tail)),
        }
    return out


def _normalize_team_minutes_budget(players, target_minutes=None, per_player_cap=None):
    """Scale Available minutes toward ~240 and cap individuals (AT6)."""
    target = float(PLAYER_MINUTES_TARGET if target_minutes is None else target_minutes)
    cap = float(PLAYER_MINUTES_CAP if per_player_cap is None else per_player_cap)
    if not players:
        return players
    active = [
        p for p in players
        if float(p.get('availability_multiplier', 0.0) or 0.0) > 0.0
        and str(p.get('availability', '')).lower() != 'out'
    ]
    if not active:
        return players
    for p in active:
        p['projected_minutes'] = min(cap, max(0.0, float(p.get('projected_minutes', 0.0) or 0.0)))
    total = sum(float(p.get('projected_minutes', 0.0) or 0.0) for p in active)
    if total <= 0:
        share = target / max(len(active), 1)
        for p in active:
            p['projected_minutes'] = round(min(cap, share), 2)
        return players
    if total < 220.0 or total > 260.0:
        scale = target / total
        for p in active:
            p['projected_minutes'] = round(min(cap, float(p['projected_minutes']) * scale), 2)
        # Second pass if caps shrink the total again
        total2 = sum(float(p.get('projected_minutes', 0.0) or 0.0) for p in active)
        if total2 > 0 and (total2 < 220.0 or total2 > 260.0):
            scale2 = target / total2
            for p in active:
                p['projected_minutes'] = round(min(cap, float(p['projected_minutes']) * scale2), 2)
    return players


def _roster_players_frame():
    """Current rosters: roster_players (ESPN sync) when a database is configured, else players_raw.csv.

    Returns (frame, source). frame has the players_raw.csv columns (PLAYER_ID = NBA person id).
    """
    db = roster_store.load_active_roster()
    if db is not None:
        return db['frame'].copy(), 'database'
    if not os.path.exists(PLAYERS_RAW_PATH):
        return pd.DataFrame(), 'missing'
    return read_csv_cached(PLAYERS_RAW_PATH), 'csv'


def _roster_freshness(team_ids) -> dict:
    """roster_as_of_utc / staleness for a response. The CSV snapshot has no trustworthy date, so it is stale."""
    db = roster_store.load_active_roster()
    if db is None:
        return {
            'roster_source': 'csv_snapshot' if os.path.exists(PLAYERS_RAW_PATH) else 'missing',
            'roster_as_of_utc': None,
            'roster_age_days': None,
            'roster_is_stale': True,
            'roster_status': 'stale',
        }
    checked = db.get('checked_at_by_team') or {}
    out = roster_store.freshness([checked.get(int(t)) for t in team_ids])
    out['roster_source'] = 'database'
    out['roster_status'] = 'stale' if out['roster_is_stale'] else 'fresh'
    return out


def _player_projection_for_team(team_id: int, team_row: pd.Series, game_date=None):
    players, roster_source = _roster_players_frame()
    if roster_source == 'missing':
        return {
            'players': [],
            'projection_method': 'unavailable: no roster source (roster_players table or players_raw.csv)',
            'projection_status': 'unavailable',
        }

    if 'TEAM_ID' in players.columns:
        players['TEAM_ID'] = pd.to_numeric(players['TEAM_ID'], errors='coerce')
        players = players[players['TEAM_ID'] == int(team_id)].copy()
    else:
        players = pd.DataFrame()
    if players.empty:
        return {
            'players': [],
            'projection_method': 'unavailable: no roster rows for team',
            'projection_status': 'unavailable',
        }

    if 'PLAYER_NAME' not in players.columns and 'PLAYER_NAME.1' in players.columns:
        players['PLAYER_NAME'] = players['PLAYER_NAME.1']
    if 'PLAYER_NAME' not in players.columns:
        players['PLAYER_NAME'] = 'Unknown'
    players['PLAYER_NAME_NORMALIZED'] = players['PLAYER_NAME'].astype(str).apply(_normalize_player_name)

    injuries = _load_injuries_projection_frame()
    injury_lookup_by_id = {}
    injury_lookup_by_name = {}
    if not injuries.empty and 'TEAM_ID' in injuries.columns and 'PLAYER_NAME' in injuries.columns:
        # Join on the current roster, not the injury row's team: a traded player's injury row can
        # still carry his old team.
        roster_ids = set(pd.to_numeric(players.get('PLAYER_ID'), errors='coerce').dropna().astype(int).tolist())
        roster_names = set(players['PLAYER_NAME_NORMALIZED'].tolist())
        injury_ids = pd.to_numeric(injuries.get('PLAYER_ID'), errors='coerce')
        injury_names = injuries['PLAYER_NAME'].astype(str).apply(_normalize_player_name)
        injuries = injuries[
            injury_ids.isin(roster_ids) | injury_names.isin(roster_names) | (injuries['TEAM_ID'] == team_id)
        ].copy()
        injuries = injuries.sort_values('GAME_DATE')
        for _, row in injuries.iterrows():
            name_key = _normalize_player_name(str(row.get('PLAYER_NAME', '')))
            player_id = row.get('PLAYER_ID')
            entry = {
                'status': str(row.get('INJURY_STATUS', 'Available')),
                'severity': float(row.get('INJURY_SEVERITY', 0.0)),
                'return_date': str(row.get('INJURY_RETURN_DATE')) if pd.notna(row.get('INJURY_RETURN_DATE')) else None,
                'is_unavailable': bool(row.get('IS_UNAVAILABLE', False)),
            }
            if pd.notna(player_id):
                try:
                    injury_lookup_by_id[int(player_id)] = entry
                except Exception:
                    pass
            if name_key:
                injury_lookup_by_name[name_key] = entry

    team_pts = _safe_float(team_row.get('pts_last10', 110.0), default=110.0)
    team_reb = _safe_float(team_row.get('reb_last10', 44.0), default=44.0)
    team_ast = _safe_float(team_row.get('ast_last10', 25.0), default=25.0)
    form_by_id = _recent_player_form_lookup(team_id)

    projections = []
    for _, player in players.iterrows():
        name = str(player.get('PLAYER_NAME', '')).strip() or 'Unknown'
        player_id = int(player['PLAYER_ID']) if 'PLAYER_ID' in player and pd.notna(player['PLAYER_ID']) else None
        normalized_name = _normalize_player_name(name)
        info = (
            injury_lookup_by_id.get(player_id)
            if player_id is not None else None
        ) or injury_lookup_by_name.get(normalized_name, {'status': 'Available', 'severity': 0.0, 'return_date': None, 'is_unavailable': False})
        severity = float(info['severity'])
        is_out_for_game = _is_player_out_for_game(
            injury_status=info.get('status'),
            injury_return_date=info.get('return_date'),
            game_date=game_date,
            severity=severity,
            is_unavailable=bool(info.get('is_unavailable', False)),
        )
        if is_out_for_game:
            availability_mult = 0.0
            availability = 'Out'
        elif severity >= 2.0:
            availability_mult = 0.1
            availability = 'Out'
        elif severity >= 1.2:
            availability_mult = 0.6
            availability = 'Questionable'
        elif severity >= 0.5:
            availability_mult = 0.85
            availability = 'Probable'
        else:
            availability_mult = 1.0
            availability = 'Available'

        form = form_by_id.get(player_id, {}) if player_id is not None else {}
        # Floor tiny shares so bench players with logs still differentiate; never uniform roster split.
        raw_min = max(0.0, float(form.get('min_last10', 0.0) or 0.0))
        raw_pts = max(0.0, float(form.get('pts_last10', 0.0) or 0.0))
        raw_reb = max(0.0, float(form.get('reb_last10', 0.0) or 0.0))
        raw_ast = max(0.0, float(form.get('ast_last10', 0.0) or 0.0))
        if raw_min <= 0.0 and availability_mult > 0.0:
            # Unknown form: tiny prior so they don't steal starter minutes equally.
            raw_min = 4.0
            raw_pts = max(1.5, team_pts / 40.0)
            raw_reb = max(0.5, team_reb / 40.0)
            raw_ast = max(0.3, team_ast / 40.0)

        projections.append({
            'player_id': player_id,
            'player_name': name,
            'team_id': int(team_id),
            'availability': availability,
            'injury_status': info['status'],
            'injury_return_date': info['return_date'],
            'availability_multiplier': availability_mult,
            'projection_source': 'heuristic_role_split',
            '_raw_min': raw_min * availability_mult,
            '_raw_pts': raw_pts * availability_mult,
            '_raw_reb': raw_reb * availability_mult,
            '_raw_ast': raw_ast * availability_mult,
            'form_games': int(form.get('games_count', 0) or 0),
        })

    weight_min = sum(p['_raw_min'] for p in projections) or 1.0
    weight_pts = sum(p['_raw_pts'] for p in projections) or 1.0
    weight_reb = sum(p['_raw_reb'] for p in projections) or 1.0
    weight_ast = sum(p['_raw_ast'] for p in projections) or 1.0

    for player in projections:
        share_min = player['_raw_min'] / weight_min
        share_pts = player['_raw_pts'] / weight_pts
        share_reb = player['_raw_reb'] / weight_reb
        share_ast = player['_raw_ast'] / weight_ast
        player['projected_minutes'] = round(min(PLAYER_MINUTES_CAP, PLAYER_MINUTES_TARGET * share_min), 2)
        player['projected_points'] = round(team_pts * share_pts, 2)
        player['projected_rebounds'] = round(team_reb * share_reb, 2)
        player['projected_assists'] = round(team_ast * share_ast, 2)
        for key in ('_raw_min', '_raw_pts', '_raw_reb', '_raw_ast'):
            player.pop(key, None)

    projections = _normalize_team_minutes_budget(projections)
    projections = sorted(projections, key=lambda x: x['projected_points'], reverse=True)
    projections = [attach_photo_url(p) for p in projections]
    return {
        'players': projections,
        'projection_method': (
            'Role-weighted heuristic from player last-10 minutes/pts/reb/ast shares '
            '(scaled to team totals); not an equal roster split.'
        ),
        'projection_status': 'degraded_heuristic',
    }


def _latest_team_vegas_context(team_id: int):
    if not os.path.exists(PROCESSED_DATA_PATH):
        return {"VEGAS_IMPLIED_TEAM_TOTAL_10": 110.0}
    try:
        df = read_csv_cached(PROCESSED_DATA_PATH)
    except Exception:
        return {"VEGAS_IMPLIED_TEAM_TOTAL_10": 110.0}
    if df.empty or "TEAM_ID" not in df.columns:
        return {"VEGAS_IMPLIED_TEAM_TOTAL_10": 110.0}
    df["TEAM_ID"] = pd.to_numeric(df["TEAM_ID"], errors="coerce")
    team = df[df["TEAM_ID"] == int(team_id)].copy()
    if team.empty:
        return {"VEGAS_IMPLIED_TEAM_TOTAL_10": 110.0}
    if "GAME_DATE" in team.columns:
        team["GAME_DATE"] = pd.to_datetime(team["GAME_DATE"], errors="coerce")
        team = team.sort_values("GAME_DATE")

    implied = None
    if "TOTAL_POINT" in team.columns and "TEAM_SPREAD_POINT" in team.columns:
        total = pd.to_numeric(team["TOTAL_POINT"], errors="coerce")
        spread = pd.to_numeric(team["TEAM_SPREAD_POINT"], errors="coerce")
        implied = (total / 2.0) - (spread / 2.0)
    if implied is None or implied.dropna().empty:
        implied = pd.to_numeric(team.get("pts_last10"), errors="coerce")
    if implied is None or implied.dropna().empty:
        return {"VEGAS_IMPLIED_TEAM_TOTAL_10": 110.0}
    return {"VEGAS_IMPLIED_TEAM_TOTAL_10": float(implied.dropna().tail(10).mean())}


def _latest_opponent_context(opponent_team_id: Optional[int]):
    fallback = {
        "OPP_DEF_PTS_ALLOWED_30": 112.0,
        "OPP_DEF_REB_ALLOWED_30": 44.0,
        "OPP_DEF_AST_ALLOWED_30": 25.0,
        "OPP_PACE_30": 99.0,
    }
    if opponent_team_id is None or not os.path.exists(PROCESSED_DATA_PATH):
        return fallback
    try:
        df = read_csv_cached(PROCESSED_DATA_PATH)
    except Exception:
        return fallback
    required = {"TEAM_ID", "PTS", "REB", "AST"}
    if df.empty or not required.issubset(df.columns):
        return fallback
    home_col = "HOME_TEAM" if "HOME_TEAM" in df.columns else None
    away_col = "AWAY_TEAM" if "AWAY_TEAM" in df.columns else None
    if home_col is None or away_col is None:
        return fallback

    work = df.copy()
    work["TEAM_ID"] = pd.to_numeric(work["TEAM_ID"], errors="coerce")
    work["_HOME_TEAM"] = pd.to_numeric(work[home_col], errors="coerce")
    work["_AWAY_TEAM"] = pd.to_numeric(work[away_col], errors="coerce")
    work["PTS"] = pd.to_numeric(work["PTS"], errors="coerce")
    work["REB"] = pd.to_numeric(work["REB"], errors="coerce")
    work["AST"] = pd.to_numeric(work["AST"], errors="coerce")
    work = work.dropna(subset=["TEAM_ID", "_HOME_TEAM", "_AWAY_TEAM", "PTS", "REB", "AST"]).copy()
    if work.empty:
        return fallback
    work["OPPONENT_ID"] = np.where(
        work["TEAM_ID"] == work["_HOME_TEAM"],
        work["_AWAY_TEAM"],
        np.where(work["TEAM_ID"] == work["_AWAY_TEAM"], work["_HOME_TEAM"], np.nan),
    )
    work = work.dropna(subset=["OPPONENT_ID"]).copy()
    if work.empty:
        return fallback
    vs = work[work["OPPONENT_ID"] == int(opponent_team_id)].copy()
    if vs.empty:
        return fallback

    pace_series = None
    if {"FGA", "FTA", "OREB", "TOV"}.issubset(vs.columns):
        fga = pd.to_numeric(vs["FGA"], errors="coerce")
        fta = pd.to_numeric(vs["FTA"], errors="coerce")
        oreb = pd.to_numeric(vs["OREB"], errors="coerce")
        tov = pd.to_numeric(vs["TOV"], errors="coerce")
        pace_series = fga + 0.44 * fta - oreb + tov
    if pace_series is None or pace_series.dropna().empty:
        pace_val = fallback["OPP_PACE_30"]
    else:
        pace_val = float(pace_series.dropna().tail(30).mean())

    return {
        "OPP_DEF_PTS_ALLOWED_30": float(vs["PTS"].tail(30).mean()),
        "OPP_DEF_REB_ALLOWED_30": float(vs["REB"].tail(30).mean()),
        "OPP_DEF_AST_ALLOWED_30": float(vs["AST"].tail(30).mean()),
        "OPP_PACE_30": pace_val,
    }


def _team_absence_context(team_id: int, game_date=None):
    injuries = _load_injuries_projection_frame()
    if injuries.empty or "TEAM_ID" not in injuries.columns:
        return {"TEAM_ABSENT_SEVERITY": 0.0, "TEAM_ABSENT_COUNT": 0.0}
    work = injuries.copy()
    work["TEAM_ID"] = pd.to_numeric(work["TEAM_ID"], errors="coerce")
    work = work.dropna(subset=["TEAM_ID"]).copy()
    work["TEAM_ID"] = work["TEAM_ID"].astype(int)
    work = work[work["TEAM_ID"] == int(team_id)]
    if work.empty:
        return {"TEAM_ABSENT_SEVERITY": 0.0, "TEAM_ABSENT_COUNT": 0.0}
    if "GAME_DATE" in work.columns:
        work["GAME_DATE"] = pd.to_datetime(work.get("GAME_DATE"), errors="coerce")
    date_limit = pd.to_datetime(game_date, errors="coerce")
    if pd.notna(date_limit) and "GAME_DATE" in work.columns:
        work = work[work["GAME_DATE"] <= date_limit]
    if work.empty:
        return {"TEAM_ABSENT_SEVERITY": 0.0, "TEAM_ABSENT_COUNT": 0.0}
    sev = pd.to_numeric(work.get("INJURY_SEVERITY"), errors="coerce").fillna(0.0)
    count = float((sev >= 1.0).sum())
    return {"TEAM_ABSENT_SEVERITY": float(sev.sum()), "TEAM_ABSENT_COUNT": count}


def _player_feature_frame_for_inference(
    player_logs: pd.DataFrame,
    player_id: int,
    team_id: int,
    opponent_team_id: Optional[int] = None,
    context_cache: Optional[Dict[tuple, Dict[str, float]]] = None,
):
    # Team / opponent context is identical for every player on a roster, so callers pass one
    # dict per request and each context is computed once instead of once per player.
    if context_cache is None:
        context_cache = {}
    logs = player_logs[player_logs['PLAYER_ID'] == player_id].copy()
    if logs.empty:
        return None
    logs = logs.sort_values('GAME_DATE')
    latest = logs.iloc[-1]

    def _recent_mean(column, n):
        if column not in logs.columns:
            return 0.0
        values = pd.to_numeric(logs[column], errors='coerce').dropna()
        if values.empty:
            return 0.0
        return float(values.tail(n).mean())

    prev_date = logs['GAME_DATE'].iloc[-2] if len(logs) > 1 else logs['GAME_DATE'].iloc[-1]
    rest_days = (logs['GAME_DATE'].iloc[-1] - prev_date).days if pd.notna(prev_date) else 5
    rest_days = float(max(0, min(rest_days, 14)))
    home = 1.0 if 'MATCHUP' in latest and isinstance(latest['MATCHUP'], str) and 'vs.' in latest['MATCHUP'] else 0.0

    role_guard = _recent_mean('AST', 10) / max(_recent_mean('AST', 10) + _recent_mean('REB', 10), 1e-6)
    role_big = _recent_mean('REB', 10) / max(_recent_mean('AST', 10) + _recent_mean('REB', 10), 1e-6)
    min_share = _recent_mean('MIN', 10) / max(240.0, 1.0)
    features = {
        'MIN_LAST5': _recent_mean('MIN', 5),
        'PTS_LAST5': _recent_mean('PTS', 5),
        'REB_LAST5': _recent_mean('REB', 5),
        'AST_LAST5': _recent_mean('AST', 5),
        'MIN_LAST10': _recent_mean('MIN', 10),
        'PTS_LAST10': _recent_mean('PTS', 10),
        'REB_LAST10': _recent_mean('REB', 10),
        'AST_LAST10': _recent_mean('AST', 10),
        'FG_PCT_LAST10': _recent_mean('FG_PCT', 10),
        'FG3_PCT_LAST10': _recent_mean('FG3_PCT', 10),
        'FT_PCT_LAST10': _recent_mean('FT_PCT', 10),
        'HOME': home,
        'REST_DAYS': rest_days,
        'INJURY_SEVERITY': 0.0,  # set from injuries below
        'GAME_NUMBER': float(len(logs) + 1),
        'MIN_ROLE_SHARE': float(max(0.01, min(0.9, min_share))),
        'PLAYER_ROLE_GUARD_SCORE': float(max(0.0, min(1.0, role_guard))),
        'PLAYER_ROLE_BIG_SCORE': float(max(0.0, min(1.0, role_big))),
    }
    opp_key = ('opponent', opponent_team_id)
    if opp_key not in context_cache:
        context_cache[opp_key] = _latest_opponent_context(opponent_team_id)
    vegas_key = ('vegas', team_id)
    if vegas_key not in context_cache:
        context_cache[vegas_key] = _latest_team_vegas_context(team_id)
    absence_key = ('absence', team_id, str(latest.get('GAME_DATE')))
    if absence_key not in context_cache:
        context_cache[absence_key] = _team_absence_context(team_id, game_date=latest.get('GAME_DATE'))
    features.update(context_cache[opp_key])
    features.update(context_cache[vegas_key])
    features.update(context_cache[absence_key])
    features['OPP_VS_GUARD_AST_ALLOWED_30'] = float(features.get('OPP_DEF_AST_ALLOWED_30', 25.0))
    features['OPP_VS_BIG_REB_ALLOWED_30'] = float(features.get('OPP_DEF_REB_ALLOWED_30', 44.0))
    return features


_OPPONENT_FACTOR_CACHE: Dict[int, Dict[str, float]] = {}


def _opponent_adjustment_factors(opponent_team_id: Optional[int]):
    if opponent_team_id is None:
        return {'points_factor': 1.0, 'rebounds_factor': 1.0, 'assists_factor': 1.0, 'source': 'none'}
    try:
        opp_id = int(opponent_team_id)
    except Exception:
        return {'points_factor': 1.0, 'rebounds_factor': 1.0, 'assists_factor': 1.0, 'source': 'none'}
    if opp_id in _OPPONENT_FACTOR_CACHE:
        return _OPPONENT_FACTOR_CACHE[opp_id]
    if not os.path.exists(PROCESSED_DATA_PATH):
        return {'points_factor': 1.0, 'rebounds_factor': 1.0, 'assists_factor': 1.0, 'source': 'missing_processed'}
    try:
        df = read_csv_cached(PROCESSED_DATA_PATH)
    except Exception:
        return {'points_factor': 1.0, 'rebounds_factor': 1.0, 'assists_factor': 1.0, 'source': 'read_error'}
    home_col = 'HOME_TEAM' if 'HOME_TEAM' in df.columns else ('HOME_TEAM_ID' if 'HOME_TEAM_ID' in df.columns else None)
    away_col = 'AWAY_TEAM' if 'AWAY_TEAM' in df.columns else ('AWAY_TEAM_ID' if 'AWAY_TEAM_ID' in df.columns else None)
    needed = {'TEAM_ID', 'PTS', 'REB', 'AST'}
    if df.empty or not needed.issubset(df.columns) or (
        (home_col is None or away_col is None) and 'GAME_ID' not in df.columns
    ):
        return {'points_factor': 1.0, 'rebounds_factor': 1.0, 'assists_factor': 1.0, 'source': 'missing_columns'}
    work = df.copy()
    work['TEAM_ID'] = pd.to_numeric(work['TEAM_ID'], errors='coerce')
    # games_with_features.csv has one row per team per game and no home/away team-id columns;
    # without them the GAME_ID pairing branch below finds each row's opponent.
    work['_HOME_TEAM'] = pd.to_numeric(work[home_col], errors='coerce') if home_col else np.nan
    work['_AWAY_TEAM'] = pd.to_numeric(work[away_col], errors='coerce') if away_col else np.nan
    for stat in ['PTS', 'REB', 'AST']:
        work[stat] = pd.to_numeric(work[stat], errors='coerce')
    work = work.dropna(subset=['TEAM_ID', 'PTS', 'REB', 'AST'])
    if work.empty:
        return {'points_factor': 1.0, 'rebounds_factor': 1.0, 'assists_factor': 1.0, 'source': 'empty'}

    if work['_HOME_TEAM'].notna().any() and work['_AWAY_TEAM'].notna().any():
        work = work.dropna(subset=['_HOME_TEAM', '_AWAY_TEAM']).copy()
        work['OPPONENT_ID'] = np.where(
            work['TEAM_ID'] == work['_HOME_TEAM'],
            work['_AWAY_TEAM'],
            np.where(work['TEAM_ID'] == work['_AWAY_TEAM'], work['_HOME_TEAM'], np.nan)
        )
        source = 'home_away_columns'
    elif 'GAME_ID' in work.columns:
        work['GAME_ID'] = work['GAME_ID'].astype(str)
        work = work.dropna(subset=['GAME_ID']).copy()
        game_to_teams = work.groupby('GAME_ID')['TEAM_ID'].agg(lambda s: sorted(set(s.astype(int).tolist())))
        opponent_map = {}
        for gid, teams in game_to_teams.items():
            if len(teams) != 2:
                continue
            opponent_map[(gid, teams[0])] = teams[1]
            opponent_map[(gid, teams[1])] = teams[0]
        work['OPPONENT_ID'] = work.apply(
            lambda r: opponent_map.get((str(r['GAME_ID']), int(r['TEAM_ID']))),
            axis=1
        )
        source = 'game_pairing'
    else:
        return {'points_factor': 1.0, 'rebounds_factor': 1.0, 'assists_factor': 1.0, 'source': 'missing_opponent_map'}

    work = work.dropna(subset=['OPPONENT_ID'])
    if work.empty:
        return {'points_factor': 1.0, 'rebounds_factor': 1.0, 'assists_factor': 1.0, 'source': 'empty_opponent_map'}
    vs = work[work['OPPONENT_ID'] == opp_id]
    if vs.empty:
        factors = {'points_factor': 1.0, 'rebounds_factor': 1.0, 'assists_factor': 1.0, 'source': 'no_history'}
        _OPPONENT_FACTOR_CACHE[opp_id] = factors
        return factors

    def _factor(stat):
        league_avg = float(work[stat].mean()) if not work.empty else 0.0
        allowed = float(vs[stat].mean()) if not vs.empty else league_avg
        if league_avg <= 0:
            return 1.0
        return float(max(0.9, min(1.1, allowed / league_avg)))

    factors = {
        'points_factor': _factor('PTS'),
        'rebounds_factor': _factor('REB'),
        'assists_factor': _factor('AST'),
        'source': f'opponent_{opp_id}_history_{source}',
    }
    _OPPONENT_FACTOR_CACHE[opp_id] = factors
    return factors


def _redistribute_absence_impact(players):
    if not players:
        return players
    available = [p for p in players if str(p.get('availability', '')).lower() != 'out']
    out_players = [p for p in players if str(p.get('availability', '')).lower() == 'out']
    if not available or not out_players:
        return players

    missing_minutes = sum(float(p.get('_raw_projected_minutes', 0.0)) for p in out_players)
    missing_points = sum(float(p.get('_raw_projected_points', 0.0)) for p in out_players)
    missing_rebounds = sum(float(p.get('_raw_projected_rebounds', 0.0)) for p in out_players)
    missing_assists = sum(float(p.get('_raw_projected_assists', 0.0)) for p in out_players)

    if missing_minutes <= 0 and missing_points <= 0 and missing_rebounds <= 0 and missing_assists <= 0:
        return players

    def _role_scores(player):
        ast = float(player.get('_ast_last10', 0.0))
        reb = float(player.get('_reb_last10', 0.0))
        denom = max(ast + reb, 1e-6)
        guard = max(0.0, min(1.0, ast / denom))
        big = max(0.0, min(1.0, reb / denom))
        return guard, big

    out_guard = 0.0
    out_big = 0.0
    for p in out_players:
        g, b = _role_scores(p)
        role_weight = max(float(p.get('_raw_projected_minutes', 0.0)), 1.0)
        out_guard += g * role_weight
        out_big += b * role_weight
    out_role_total = max(out_guard + out_big, 1e-6)
    out_guard_share = out_guard / out_role_total
    out_big_share = out_big / out_role_total

    def _weights(keys, role_alignment=None):
        weights = []
        for p in available:
            val = 1.0
            for k, floor in keys:
                val *= max(float(p.get(k, floor)), floor)
            if role_alignment:
                g, b = _role_scores(p)
                align = (
                    out_guard_share * (g if role_alignment == 'guard' else 0.0) +
                    out_big_share * (b if role_alignment == 'big' else 0.0)
                )
                # Keep a floor to avoid zeroing non-matching players entirely.
                val *= max(0.35, align * 2.0)
            weights.append(val)
        total = sum(weights) or 1.0
        return [w / total for w in weights]

    w_min = _weights([('_min_last10', 8.0)])
    w_pts = _weights([('_min_last10', 8.0), ('_pts_last10', 2.0)], role_alignment='guard')
    # Rebounds should flow more to "big-like" profiles when a big is out.
    w_reb = _weights([('_min_last10', 8.0), ('_reb_last10', 1.0)], role_alignment='big')
    w_ast = _weights([('_min_last10', 8.0), ('_ast_last10', 1.0)], role_alignment='guard')

    for idx, p in enumerate(available):
        p['projected_minutes'] = round(min(44.0, float(p.get('projected_minutes', 0.0)) + missing_minutes * 0.9 * w_min[idx]), 2)
        p['projected_points'] = round(max(0.0, float(p.get('projected_points', 0.0)) + missing_points * 0.9 * w_pts[idx]), 2)
        p['projected_rebounds'] = round(max(0.0, float(p.get('projected_rebounds', 0.0)) + missing_rebounds * 0.9 * w_reb[idx]), 2)
        p['projected_assists'] = round(max(0.0, float(p.get('projected_assists', 0.0)) + missing_assists * 0.9 * w_ast[idx]), 2)
        for key in [
            'projected_minutes_ci_low', 'projected_minutes_ci_high',
            'projected_points_ci_low', 'projected_points_ci_high',
            'projected_rebounds_ci_low', 'projected_rebounds_ci_high',
            'projected_assists_ci_low', 'projected_assists_ci_high',
        ]:
            if key in p:
                p[key] = round(max(0.0, float(p[key])), 2)
    return players


def _apply_opponent_context(players, opponent_factors):
    if not players:
        return players
    pf = float(opponent_factors.get('points_factor', 1.0))
    rf = float(opponent_factors.get('rebounds_factor', 1.0))
    af = float(opponent_factors.get('assists_factor', 1.0))
    pace_like = max(0.95, min(1.05, (pf + 1.0) / 2.0))

    for p in players:
        if str(p.get('availability', '')).lower() == 'out':
            p['projected_minutes'] = 0.0
            p['projected_points'] = 0.0
            p['projected_rebounds'] = 0.0
            p['projected_assists'] = 0.0
            for key in [
                'projected_minutes_ci_low', 'projected_minutes_ci_high',
                'projected_points_ci_low', 'projected_points_ci_high',
                'projected_rebounds_ci_low', 'projected_rebounds_ci_high',
                'projected_assists_ci_low', 'projected_assists_ci_high',
            ]:
                if key in p:
                    p[key] = 0.0
            continue
        p['projected_minutes'] = round(max(0.0, float(p.get('projected_minutes', 0.0)) * pace_like), 2)
        p['projected_points'] = round(max(0.0, float(p.get('projected_points', 0.0)) * pf), 2)
        p['projected_rebounds'] = round(max(0.0, float(p.get('projected_rebounds', 0.0)) * rf), 2)
        p['projected_assists'] = round(max(0.0, float(p.get('projected_assists', 0.0)) * af), 2)
        if 'projected_minutes_ci_low' in p:
            p['projected_minutes_ci_low'] = round(max(0.0, float(p['projected_minutes_ci_low']) * pace_like), 2)
            p['projected_minutes_ci_high'] = round(max(0.0, float(p['projected_minutes_ci_high']) * pace_like), 2)
        if 'projected_points_ci_low' in p:
            p['projected_points_ci_low'] = round(max(0.0, float(p['projected_points_ci_low']) * pf), 2)
            p['projected_points_ci_high'] = round(max(0.0, float(p['projected_points_ci_high']) * pf), 2)
        if 'projected_rebounds_ci_low' in p:
            p['projected_rebounds_ci_low'] = round(max(0.0, float(p['projected_rebounds_ci_low']) * rf), 2)
            p['projected_rebounds_ci_high'] = round(max(0.0, float(p['projected_rebounds_ci_high']) * rf), 2)
        if 'projected_assists_ci_low' in p:
            p['projected_assists_ci_low'] = round(max(0.0, float(p['projected_assists_ci_low']) * af), 2)
            p['projected_assists_ci_high'] = round(max(0.0, float(p['projected_assists_ci_high']) * af), 2)
    return players


def _model_based_player_projection(team_id: int, game_date=None, opponent_team_id: Optional[int] = None):
    if not isinstance(player_projection_artifact, dict):
        return None
    if not os.path.exists(PLAYER_LOGS_PATH):
        return None

    model = player_projection_artifact.get('model')
    minutes_model = player_projection_artifact.get('minutes_model')
    rate_model = player_projection_artifact.get('rate_model')
    feature_columns = player_projection_artifact.get('feature_columns') or []
    target_columns = player_projection_artifact.get('target_columns') or ['PTS', 'REB', 'AST']
    if (model is None and (minutes_model is None or rate_model is None)) or not feature_columns:
        return None

    players, _roster_source = _roster_players_frame()
    if players.empty or 'TEAM_ID' not in players.columns:
        return None
    players['TEAM_ID'] = pd.to_numeric(players['TEAM_ID'], errors='coerce')
    players = players[players['TEAM_ID'] == int(team_id)].copy()
    if players.empty or 'PLAYER_ID' not in players.columns:
        return None
    players['PLAYER_ID'] = pd.to_numeric(players['PLAYER_ID'], errors='coerce')
    players = players.dropna(subset=['PLAYER_ID'])
    players['PLAYER_ID'] = players['PLAYER_ID'].astype(int)
    if players.empty:
        return None
    if 'PLAYER_NAME' not in players.columns and 'PLAYER_NAME.1' in players.columns:
        players['PLAYER_NAME'] = players['PLAYER_NAME.1']
    players['PLAYER_NAME'] = players.get('PLAYER_NAME', 'Unknown').astype(str)
    players['PLAYER_NAME_NORMALIZED'] = players['PLAYER_NAME'].apply(_normalize_player_name)

    logs = read_csv_cached(PLAYER_LOGS_PATH)
    if logs.empty or 'PLAYER_ID' not in logs.columns:
        return None
    logs['PLAYER_ID'] = pd.to_numeric(logs['PLAYER_ID'], errors='coerce')
    logs = logs.dropna(subset=['PLAYER_ID']).copy()
    logs['PLAYER_ID'] = logs['PLAYER_ID'].astype(int)
    logs['GAME_DATE'] = _utc_naive(logs.get('GAME_DATE'))
    logs = logs.dropna(subset=['GAME_DATE'])
    if logs.empty:
        return None

    injuries = _load_injuries_projection_frame()
    injury_map = {}
    injury_name_map = {}
    if not injuries.empty and 'PLAYER_ID' in injuries.columns:
        injuries = injuries.dropna(subset=['PLAYER_ID']).copy()
        injuries['PLAYER_ID'] = injuries['PLAYER_ID'].astype(int)
        injuries['INJURY_STATUS'] = injuries.get('INJURY_STATUS', '').astype(str)
        injuries['GAME_DATE_SORT'] = injuries.get('GAME_DATE')
        injuries = injuries.sort_values('GAME_DATE_SORT')
        for _, row in injuries.iterrows():
            injury_map[int(row['PLAYER_ID'])] = {
                'severity': float(row.get('INJURY_SEVERITY', 0.0)),
                'status': str(row.get('INJURY_STATUS', 'Available')) or 'Available',
                'return_date': str(row.get('INJURY_RETURN_DATE')) if pd.notna(row.get('INJURY_RETURN_DATE')) else None,
                'is_unavailable': bool(row.get('IS_UNAVAILABLE', False)),
            }
            normalized = _normalize_player_name(str(row.get('PLAYER_NAME', '')))
            if normalized:
                injury_name_map[normalized] = injury_map[int(row['PLAYER_ID'])]

    rows = []
    meta = []
    context_cache: Dict[tuple, Dict[str, float]] = {}
    for _, player in players.iterrows():
        player_id = int(player['PLAYER_ID'])
        features = _player_feature_frame_for_inference(
            logs,
            player_id,
            team_id,
            opponent_team_id=opponent_team_id,
            context_cache=context_cache,
        )
        if not features:
            continue
        normalized_name = _normalize_player_name(str(player.get('PLAYER_NAME', '')))
        injury = injury_map.get(player_id) or injury_name_map.get(normalized_name) or {'severity': 0.0, 'status': 'Available', 'return_date': None, 'is_unavailable': False}
        is_out_for_game = _is_player_out_for_game(
            injury_status=injury.get('status'),
            injury_return_date=injury.get('return_date'),
            game_date=game_date,
            severity=float(injury.get('severity', 0.0)),
            is_unavailable=bool(injury.get('is_unavailable', False)),
        )
        features['INJURY_SEVERITY'] = float(injury['severity'])
        row = {col: _safe_float(features.get(col, 0.0), default=0.0) for col in feature_columns}
        rows.append(row)
        meta.append({
            'player_id': player_id,
            'player_name': str(player.get('PLAYER_NAME', 'Unknown')),
            'team_id': int(team_id),
            'injury_status': injury['status'],
            'injury_severity': float(injury['severity']),
            'injury_return_date': injury.get('return_date'),
            'is_out_for_game': bool(is_out_for_game),
            'min_last10': float(features.get('MIN_LAST10', 0.0)),
            'pts_last10': float(features.get('PTS_LAST10', 0.0)),
            'reb_last10': float(features.get('REB_LAST10', 0.0)),
            'ast_last10': float(features.get('AST_LAST10', 0.0)),
        })

    if not rows:
        return None

    X = pd.DataFrame(rows)[feature_columns].fillna(0.0)
    is_two_stage = minutes_model is not None and rate_model is not None
    uncertainty = player_projection_artifact.get('uncertainty', {}) if isinstance(player_projection_artifact, dict) else {}
    z_value = float(uncertainty.get('z_value', PLAYER_CONFIDENCE_Z))
    min_sigma = float(uncertainty.get('minutes_rmse', 3.0))
    pts_sigma = float(uncertainty.get('PTS_rmse', 4.0))
    reb_sigma = float(uncertainty.get('REB_rmse', 2.5))
    ast_sigma = float(uncertainty.get('AST_rmse', 2.0))
    if is_two_stage:
        pred_minutes = np.clip(minutes_model.predict(X), 0.0, 48.0)
        pred_rates = np.clip(rate_model.predict(X), 0.0, None)
        pred = pred_rates * np.asarray(pred_minutes).reshape(-1, 1)
    else:
        pred = model.predict(X)
        pred_minutes = np.asarray([_safe_float(r.get('MIN_LAST10', 24.0), default=24.0) for r in rows], dtype=float)
        pred_minutes = np.clip(pred_minutes, 0.0, 48.0)
    projections = []
    for idx, m in enumerate(meta):
        pts = max(0.0, float(pred[idx][0])) if len(target_columns) > 0 else 0.0
        reb = max(0.0, float(pred[idx][1])) if len(target_columns) > 1 else 0.0
        ast = max(0.0, float(pred[idx][2])) if len(target_columns) > 2 else 0.0
        minutes = max(0.0, float(pred_minutes[idx]))
        if m.get('is_out_for_game'):
            pts, reb, ast, minutes = 0.0, 0.0, 0.0, 0.0
        projections.append({
            'player_id': m['player_id'],
            'player_name': m['player_name'],
            'team_id': m.get('team_id'),
            'injury_status': m['injury_status'],
            'injury_severity': m['injury_severity'],
            'injury_return_date': m.get('injury_return_date'),
            'availability': (
                'Out' if m.get('is_out_for_game') else (
                    'Out' if m['injury_severity'] >= 2.0 else (
                        'Questionable' if m['injury_severity'] >= 1.2 else (
                            'Probable' if m['injury_severity'] >= 0.5 else 'Available'
                        )
                    )
                )
            ),
            'projected_minutes': round(minutes, 2),
            'projected_points': round(pts, 2),
            'projected_rebounds': round(reb, 2),
            'projected_assists': round(ast, 2),
            'projected_minutes_ci_low': round(max(0.0, minutes - z_value * min_sigma), 2),
            'projected_minutes_ci_high': round(max(0.0, minutes + z_value * min_sigma), 2),
            'projected_points_ci_low': round(max(0.0, pts - z_value * pts_sigma), 2),
            'projected_points_ci_high': round(max(0.0, pts + z_value * pts_sigma), 2),
            'projected_rebounds_ci_low': round(max(0.0, reb - z_value * reb_sigma), 2),
            'projected_rebounds_ci_high': round(max(0.0, reb + z_value * reb_sigma), 2),
            'projected_assists_ci_low': round(max(0.0, ast - z_value * ast_sigma), 2),
            'projected_assists_ci_high': round(max(0.0, ast + z_value * ast_sigma), 2),
            '_raw_projected_minutes': float(minutes),
            '_raw_projected_points': float(pts),
            '_raw_projected_rebounds': float(reb),
            '_raw_projected_assists': float(ast),
            '_min_last10': float(m.get('min_last10', 0.0)),
            '_pts_last10': float(m.get('pts_last10', 0.0)),
            '_reb_last10': float(m.get('reb_last10', 0.0)),
            '_ast_last10': float(m.get('ast_last10', 0.0)),
        })

    projections = _redistribute_absence_impact(projections)
    # Minutes are normalized (with stats scaled alongside) by projection_math.finalize_block.
    opp_factors = _opponent_adjustment_factors(opponent_team_id)
    projections = _apply_opponent_context(projections, opp_factors)

    for p in projections:
        for key in [
            '_raw_projected_minutes', '_raw_projected_points', '_raw_projected_rebounds', '_raw_projected_assists',
            '_min_last10', '_pts_last10', '_reb_last10', '_ast_last10'
        ]:
            p.pop(key, None)

    projections = sorted(projections, key=lambda x: x['projected_points'], reverse=True)
    projections = [attach_photo_url(p) for p in projections]
    return {
        'players': projections,
        'projection_method': (
            'Two-stage player model (minutes -> per-minute rates -> box score)'
            if is_two_stage else
            'Dedicated player model using player game logs (rolling form + rest + injury severity).'
        ),
        'projection_status': 'player_model',
        'player_model_loaded': True,
        'context_adjustment': {
            'absence_redistribution': True,
            'opponent_factors': opp_factors,
            'uncertainty_model': {
                'z_value': z_value,
                'minutes_rmse': min_sigma,
                'PTS_rmse': pts_sigma,
                'REB_rmse': reb_sigma,
                'AST_rmse': ast_sigma,
            },
        },
        'covered_player_ids': [p.get('player_id') for p in projections if p.get('player_id') is not None],
    }


def _merged_player_projection_for_team(
    team_id: int,
    team_row: pd.Series,
    game_date=None,
    opponent_team_id: Optional[int] = None,
):
    fallback = _player_projection_for_team(team_id, team_row, game_date=game_date)
    model_based = _model_based_player_projection(team_id, game_date=game_date, opponent_team_id=opponent_team_id)

    if not model_based:
        opp_factors = _opponent_adjustment_factors(opponent_team_id)
        fallback_players = _apply_opponent_context(fallback.get('players', []), opp_factors)
        fallback['players'] = sorted(fallback_players, key=lambda x: float(x.get('projected_points', 0.0)), reverse=True)
        fallback['context_adjustment'] = {
            'absence_redistribution': False,
            'opponent_factors': opp_factors,
        }
        fallback['coverage_note'] = (
            'Player model not loaded; using role-weighted last-10 form heuristic '
            '(not equal roster split).'
        )
        fallback['projection_status'] = fallback.get('projection_status') or 'degraded_heuristic'
        fallback['player_model_loaded'] = player_projection_artifact is not None
        return projection_math.finalize_block(fallback, team_row)

    model_players = model_based.get('players', [])
    model_method = str(model_based.get('projection_method', 'player model'))
    model_by_id = {
        p.get('player_id'): p for p in model_players
        if p.get('player_id') is not None
    }
    merged_players = []
    model_count = 0
    fallback_count = 0

    for p in fallback.get('players', []):
        pid = p.get('player_id')
        if pid in model_by_id:
            model_pred = model_by_id[pid]
            merged = p.copy()
            merged['projected_points'] = model_pred.get('projected_points', merged.get('projected_points'))
            merged['projected_rebounds'] = model_pred.get('projected_rebounds', merged.get('projected_rebounds'))
            merged['projected_assists'] = model_pred.get('projected_assists', merged.get('projected_assists'))
            if 'projected_minutes' in model_pred:
                merged['projected_minutes'] = model_pred.get('projected_minutes')
            for ci_key in (
                'projected_minutes_ci_low', 'projected_minutes_ci_high',
                'projected_points_ci_low', 'projected_points_ci_high',
                'projected_rebounds_ci_low', 'projected_rebounds_ci_high',
                'projected_assists_ci_low', 'projected_assists_ci_high',
            ):
                if ci_key in model_pred:
                    merged[ci_key] = model_pred[ci_key]
            merged['projection_source'] = 'player_model'
            model_count += 1
            merged_players.append(merged)
        else:
            p2 = p.copy()
            p2['projection_source'] = 'heuristic_role_split'
            fallback_count += 1
            merged_players.append(p2)

    merged_players = sorted(
        merged_players,
        key=lambda x: float(x.get('projected_points', 0.0)),
        reverse=True
    )
    merged_players = [attach_photo_url(p) for p in merged_players]
    status = 'player_model' if model_count > 0 and fallback_count == 0 else (
        'player_model' if model_count >= max(1, fallback_count) else 'degraded_heuristic'
    )
    if model_count > 0:
        status = 'player_model'
    context = model_based.get('context_adjustment', {}) if isinstance(model_based, dict) else {}
    block = {
        'players': merged_players,
        'projection_method': (
            f'Hybrid output: {model_method} where coverage exists, '
            'role-weighted last-10 form heuristic for uncovered players.'
        ),
        'coverage_note': (
            f"Model-covered players: {model_count}; fallback players: {fallback_count}."
        ),
        'projection_status': status,
        'player_model_loaded': True,
        'context_adjustment': context,
    }
    uncertainty = (context.get('uncertainty_model') if isinstance(context, dict) else None) or {}
    interval_model = {
        'z_value': uncertainty.get('z_value', PLAYER_CONFIDENCE_Z),
        'minutes_rmse': uncertainty.get('minutes_rmse', 3.0),
        'PTS_rmse': uncertainty.get('PTS_rmse', 4.0),
        'REB_rmse': uncertainty.get('REB_rmse', 2.5),
        'AST_rmse': uncertainty.get('AST_rmse', 2.0),
    }
    return projection_math.finalize_block(block, team_row, interval_model)


def _model_feature_names(model):
    if model is None:
        return []
    names, _estimator = _estimator_feature_names(model)
    return names


def _processed_numeric_features():
    if not os.path.exists(PROCESSED_DATA_PATH):
        return []
    try:
        df = pd.read_csv(PROCESSED_DATA_PATH, nrows=1000)
    except Exception:
        return []
    if df.empty:
        return []
    numeric_cols = df.select_dtypes(include=['number']).columns.tolist()
    return [col for col in numeric_cols if col != 'WIN']


def _percent_contribution_rows(feature_contrib_map: Dict[str, float], top_n: int = 10):
    if not feature_contrib_map:
        return []
    items = [(k, float(v)) for k, v in feature_contrib_map.items()]
    abs_sum = sum(abs(v) for _, v in items) or 1.0
    ranked = sorted(items, key=lambda kv: abs(kv[1]), reverse=True)[:top_n]
    rows = []
    for feat, contrib in ranked:
        rows.append({
            'feature': feat,
            'contribution': round(contrib, 6),
            'impact_pct': round(abs(contrib) / abs_sum * 100.0, 2),
            'direction': 'up' if contrib >= 0 else 'down',
        })
    return rows


def _baseline_linear_explanation(model, features: Dict[str, float], top_n: int = 10):
    feature_names, estimator = _estimator_feature_names(model)
    if not hasattr(estimator, 'named_steps'):
        return {'available': False, 'detail': 'Baseline explanation unavailable for this model type.'}
    scaler = estimator.named_steps.get('scaler')
    logreg = estimator.named_steps.get('logreg') or estimator.named_steps.get('model')
    if scaler is None or logreg is None or not hasattr(logreg, 'coef_'):
        return {'available': False, 'detail': 'Baseline scaler/logreg steps missing.'}
    if not feature_names:
        feature_names = list(features.keys())
    X = pd.DataFrame([{name: _safe_float(features.get(name, 0.0), default=0.0) for name in feature_names}], columns=feature_names)
    x_scaled = scaler.transform(X)[0]
    coef = np.asarray(logreg.coef_)[0]
    contrib = x_scaled * coef
    contrib_map = {name: float(val) for name, val in zip(feature_names, contrib)}
    intercept = float(np.asarray(logreg.intercept_)[0]) if hasattr(logreg, 'intercept_') else 0.0
    logit = intercept + float(np.sum(contrib))
    probability = 1.0 / (1.0 + np.exp(-logit))
    return {
        'available': True,
        'method': 'linear_contributions',
        'base_value': round(intercept, 6),
        'logit': round(float(logit), 6),
        'probability_from_explanation': round(float(probability), 6),
        'top_features': _percent_contribution_rows(contrib_map, top_n=top_n),
    }


def _tree_shap_explanation(model, features: Dict[str, float], top_n: int = 10):
    if xgb is None:
        return {'available': False, 'detail': 'xgboost not available for SHAP explanation.'}
    feature_names, estimator = _estimator_feature_names(model)
    if not hasattr(estimator, 'get_booster'):
        return {'available': False, 'detail': 'Tree model does not expose booster.'}
    if not feature_names:
        feature_names = list(features.keys())
    X = pd.DataFrame([{name: _safe_float(features.get(name, 0.0), default=0.0) for name in feature_names}], columns=feature_names)
    try:
        dm = xgb.DMatrix(X, feature_names=feature_names)
        shap_vals = estimator.get_booster().predict(dm, pred_contribs=True)[0]
        base_value = float(shap_vals[-1])
        contrib_map = {name: float(val) for name, val in zip(feature_names, shap_vals[:-1])}
        logit = base_value + float(sum(contrib_map.values()))
        probability = 1.0 / (1.0 + np.exp(-logit))
        return {
            'available': True,
            'method': 'tree_shap_pred_contribs',
            'base_value': round(base_value, 6),
            'logit': round(float(logit), 6),
            'probability_from_explanation': round(float(probability), 6),
            'top_features': _percent_contribution_rows(contrib_map, top_n=top_n),
        }
    except Exception as exc:
        return {'available': False, 'detail': f'Tree SHAP explanation failed: {exc}'}


def _prediction_explanation(model_choice: str, model, features: Dict[str, float], top_n: int = 10):
    if model_choice == 'baseline':
        return _baseline_linear_explanation(model, features, top_n=top_n)
    if model_choice == 'tree':
        return _tree_shap_explanation(model, features, top_n=top_n)
    if model_choice == 'champion':
        # Champion is usually a promoted Pipeline (logreg/histgbdt/xgb); try linear then tree.
        linear = _baseline_linear_explanation(model, features, top_n=top_n)
        if linear.get('available'):
            return linear
        return _tree_shap_explanation(model, features, top_n=top_n)
    return {'available': False, 'detail': f'No explanation implementation for model={model_choice}'}


def _short_quote(text: str, limit: int = 120):
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(text))
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + "..."
    return f"\"{text}\"" if text else ""


def _fetch_game_headlines(home_team_name: str, away_team_name: str, max_items: int = 5):
    def _pub_dt(pub_text: str):
        if not pub_text:
            return None
        try:
            dt = parsedate_to_datetime(pub_text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            return None

    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, NEWS_MAX_AGE_DAYS))
    query = f"{away_team_name} vs {home_team_name} NBA injuries"
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
    try:
        resp = requests.get(url, timeout=6, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        items = []
        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            source = (item.findtext("source") or "News").strip()
            desc = (item.findtext("description") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            if not title or not link:
                continue
            pub_dt = _pub_dt(pub)
            # Enforce strict recency so game briefs stay relevant.
            if pub_dt is None or pub_dt < cutoff:
                continue
            items.append({
                "source": source,
                "title": title,
                "url": link,
                "quote": _short_quote(desc or title, limit=110),
                "published_at": pub,
                "published_at_utc": pub_dt.isoformat(),
            })
            if len(items) >= max_items:
                break
        return items
    except Exception:
        return []


def _top_stat_recommendation(projected_player_performance):
    if not isinstance(projected_player_performance, dict):
        return None
    candidates = []
    for side, block in projected_player_performance.items():
        for p in block.get("players", []):
            if str(p.get("availability", "")).lower() == "out":
                continue
            pts = _safe_float(p.get("projected_points", 0.0))
            reb = _safe_float(p.get("projected_rebounds", 0.0))
            ast = _safe_float(p.get("projected_assists", 0.0))
            mins = _safe_float(p.get("projected_minutes", 0.0))
            best_stat = max([("PTS", pts), ("REB", reb), ("AST", ast)], key=lambda x: x[1])
            confidence = min(99.0, max(55.0, 55.0 + mins * 0.8 + best_stat[1] * 0.5))
            candidates.append({
                "team_side": side,
                "player_id": p.get("player_id"),
                "player_name": p.get("player_name"),
                "photo_url": p.get("photo_url"),
                "stat": best_stat[0],
                "projected_value": round(float(best_stat[1]), 2),
                "projected_minutes": round(float(mins), 2),
                "confidence_pct": round(confidence, 1),
                "reason": (
                    f"{p.get('player_name')} projects for {best_stat[1]:.1f} {best_stat[0]} "
                    f"in {mins:.1f} minutes with availability={p.get('availability','Available')}."
                ),
            })
    if not candidates:
        return None
    candidates = sorted(candidates, key=lambda x: (x["confidence_pct"], x["projected_value"]), reverse=True)
    return candidates[0]


def _advisory_narrative(game, probability_report, top_recommendation, headlines):
    home_name = game.get("home_team_name", "Home")
    away_name = game.get("away_team_name", "Away")
    home_pct = float(probability_report.get("home_win_probability", 0.5)) * 100.0
    away_pct = float(probability_report.get("away_win_probability", 0.5)) * 100.0
    edge_team = home_name if home_pct >= away_pct else away_name
    edge = abs(home_pct - away_pct)
    tone = "strong edge" if edge >= 12 else ("moderate edge" if edge >= 6 else "tight matchup")
    line1 = (
        f"Model lean: {edge_team} ({home_pct:.1f}% vs {away_pct:.1f}%) with a {tone} "
        f"of {edge:.1f} percentage points."
    )
    line2 = ""
    if top_recommendation:
        line2 = (
            f"Top stat angle: {top_recommendation['player_name']} {top_recommendation['stat']} "
            f"at {top_recommendation['projected_value']:.1f} (confidence {top_recommendation['confidence_pct']:.1f}%)."
        )
    line3 = "News context unavailable from feed; rely more on injury snapshot + model features." if not headlines else (
        f"News pulse: pulled {len(headlines)} recent headlines relevant to this matchup."
    )
    ci_low = probability_report.get("home_win_ci_low")
    ci_high = probability_report.get("home_win_ci_high")
    line4 = ""
    if ci_low is not None and ci_high is not None:
        line4 = f"Confidence band (home win): {float(ci_low)*100:.1f}% to {float(ci_high)*100:.1f}%."
    return " ".join([line1, line2, line3, line4]).strip()


def _load_monitoring_report():
    if not os.path.exists(MONITORING_REPORT_PATH):
        return {
            'available': False,
            'detail': 'Monitoring report not found. Run scripts/generate_monitoring_report.py or scripts/update_pipeline.py.',
        }
    try:
        import json
        with open(MONITORING_REPORT_PATH, 'r', encoding='utf-8') as fh:
            payload = json.load(fh)
        payload['available'] = True
        return payload
    except Exception as exc:
        return {'available': False, 'detail': f'Failed to read monitoring report: {exc}'}


def _availability_quality_status(stale_hours: float = AVAILABILITY_STALE_HOURS):
    status = {
        "path": INJURIES_LATEST_PATH,
        "exists": os.path.exists(INJURIES_LATEST_PATH),
        "rows": 0,
        "age_hours": None,
        "stale_hours_threshold": float(stale_hours),
        "is_stale": True,
        "is_empty": True,
        "warning": None,
    }
    if not status["exists"]:
        status["warning"] = "Availability snapshot missing (injuries_latest.csv not found)."
        return status
    try:
        frame = pd.read_csv(INJURIES_LATEST_PATH)
        status["rows"] = int(len(frame))
        status["is_empty"] = bool(frame.empty)
    except Exception:
        status["warning"] = "Availability snapshot unreadable."
        return status

    age_hours = (datetime.now(timezone.utc).timestamp() - os.path.getmtime(INJURIES_LATEST_PATH)) / 3600.0
    status["age_hours"] = round(float(age_hours), 2)
    status["is_stale"] = bool(age_hours > stale_hours)
    if status["is_empty"]:
        status["warning"] = "Availability snapshot is empty; player availability adjustments may be unreliable."
    elif status["is_stale"]:
        status["warning"] = (
            f"Availability snapshot is stale ({age_hours:.2f}h old > {stale_hours:.2f}h threshold)."
        )
    return status


def _load_prediction_quality_report():
    if not os.path.exists(PREDICTION_QUALITY_REPORT_PATH):
        return {
            "available": False,
            "detail": "Prediction quality report not found. Run scripts/generate_prediction_quality_report.py.",
        }
    try:
        with open(PREDICTION_QUALITY_REPORT_PATH, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        payload["available"] = True
        return payload
    except Exception as exc:
        return {"available": False, "detail": f"Failed to read prediction quality report: {exc}"}


def _load_schedule_source_status():
    if not os.path.exists(SCHEDULE_SOURCE_STATUS_PATH):
        return {"available": False, "detail": "schedule_source_status.json not found."}
    try:
        with open(SCHEDULE_SOURCE_STATUS_PATH, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        payload["available"] = True
        return payload
    except Exception as exc:
        return {"available": False, "detail": f"Failed to read schedule source status: {exc}"}


def _load_pipeline_status():
    if not os.path.exists(PIPELINE_STATUS_PATH):
        return {
            "available": False,
            "detail": "pipeline_status_latest.json not found. Run scripts/update_pipeline.py.",
        }
    try:
        with open(PIPELINE_STATUS_PATH, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        payload["available"] = True
        return payload
    except Exception as exc:
        return {"available": False, "detail": f"Failed to read pipeline status: {exc}"}


CALIBRATION_LOG_COLUMNS = ("game_id", "home_team_id", "home_win_probability", "model")


def _load_prediction_log_for_calibration(model_choice: str, game_ids) -> pd.DataFrame:
    # Every /predict/team call needs scored rows for this model only, not the whole log.
    # Cache briefly so Postgres is not queried per request.
    def _load():
        return prediction_store.load_prediction_log_df(
            CALIBRATION_LOG_COLUMNS,
            model=model_choice,
            game_ids=game_ids,
        )

    if prediction_store.backend() == "csv":
        return _load()
    return CACHE.get_or_set(
        f"prediction_log_calibration_df:{str(model_choice).lower()}",
        PREDICTION_LOG_DB_CACHE_SECONDS,
        _load,
    )


def _model_identity(model):
    """Two model slots that hold the same trained model (a champion promoted from the baseline) share an identity."""
    if game_model.is_game_model(model):
        return ('game', model.get('model_name'), model.get('trained_at'))
    return ('object', id(model))


def _team_probability_interval(home_prob: float, request, resolved_game_id: str, model=None, scored=None):
    """Per-game uncertainty range for the home-win probability.

    For a game model the width comes from the model itself (calibration coefficients at this game's score,
    coefficient covariance at this game's features, the holdout's calibration residual) plus the spread of
    the other *distinct* models. A champion that is the baseline is not counted twice. Legacy team-row
    models have no stored uncertainty, so they get the disagreement and default calibration pieces only.
    """
    model_choice = (request.model or DEFAULT_TEAM_MODEL or "baseline").lower()
    seen = {_model_identity(model)} if model is not None else set()
    others = []
    for alt in ["baseline", "tree", "champion"]:
        if alt == model_choice:
            continue
        try:
            _, alt_model = _resolve_model(alt)
            if _model_identity(alt_model) in seen:
                continue
            inference_df = _load_inference_features_df()
            home_row = _inference_team_row(inference_df, resolved_game_id, request.home_team_id)
            away_row = _inference_team_row(inference_df, resolved_game_id, request.away_team_id)
            if home_row is None or away_row is None:
                continue
            alt_scored = _score_matchup(alt, alt_model, home_row, away_row, request.home_team_id, request.away_team_id)
            seen.add(_model_identity(alt_model))
            others.append(float(alt_scored['home_prob']))
        except Exception:
            continue
    spread = float(np.std(others + [float(home_prob)])) if others else 0.0
    if game_model.is_game_model(model) and scored and scored.get('features'):
        interval = game_model.probability_interval(
            model, pd.DataFrame([scored['features']]), float(home_prob), others, z=TEAM_CONFIDENCE_Z,
        )
        method = 'logit_se_per_game'
        rows = int((model.get('uncertainty') or {}).get('calibration_rows') or ((model.get('split') or {}).get('calibration') or [0, 0, 0])[2] or 0)
    else:
        p = float(np.clip(home_prob, 0.02, 0.98))
        comp = {
            'calibration': game_model.DEFAULT_CALIBRATION_RMSE / (p * (1.0 - p)),
            'disagreement': float(np.std([float(np.log(q / (1 - q))) for q in others + [p]])) if others else 0.0,
        }
        se = float(np.sqrt(sum(v * v for v in comp.values())))
        centre = float(np.log(p / (1 - p)))
        interval = {
            'low': float(1 / (1 + np.exp(-(centre - TEAM_CONFIDENCE_Z * se)))),
            'high': float(1 / (1 + np.exp(-(centre + TEAM_CONFIDENCE_Z * se)))),
            'logit_se': se, 'components': {k: round(v, 4) for k, v in comp.items()},
        }
        method, rows = 'legacy_default', 0
    return {
        "home_win_ci_low": round(interval['low'], 6),
        "home_win_ci_high": round(interval['high'], 6),
        "model_spread_std": round(spread, 6),
        "num_models": len(others) + 1,
        "calibrated_halfwidth": round((interval['high'] - interval['low']) / 2.0, 6),
        "calibration_rows": rows,
        "interval_method": method,
        "interval_level": round(math.erf(TEAM_CONFIDENCE_Z / math.sqrt(2.0)), 2),
        "interval_logit_se": round(interval['logit_se'], 4),
        "interval_components": interval['components'],
    }


def _historical_calibrated_halfwidth(model_choice: str, default_halfwidth: float = 0.08):
    if not os.path.exists(PROCESSED_DATA_PATH):
        return float(default_halfwidth), 0
    try:
        actual = read_csv_cached(PROCESSED_DATA_PATH)
    except Exception:
        return float(default_halfwidth), 0
    needed_pred = {"game_id", "home_team_id", "home_win_probability", "model"}
    needed_actual = {"GAME_ID", "TEAM_ID", "WIN"}
    if actual.empty or not needed_actual.issubset(actual.columns):
        return float(default_halfwidth), 0
    completed_game_ids = actual["GAME_ID"].astype(str).unique().tolist()
    try:
        pred = _load_prediction_log_for_calibration(model_choice, completed_game_ids)
    except Exception:
        return float(default_halfwidth), 0
    if pred.empty or not needed_pred.issubset(pred.columns):
        return float(default_halfwidth), 0

    pred = pred.copy()
    pred["game_id"] = pred["game_id"].astype(str)
    pred["home_team_id"] = pd.to_numeric(pred["home_team_id"], errors="coerce")
    pred["home_win_probability"] = pd.to_numeric(pred["home_win_probability"], errors="coerce")
    pred["model"] = pred["model"].astype(str).str.lower()
    pred = pred.dropna(subset=["home_team_id", "home_win_probability"])
    if pred.empty:
        return float(default_halfwidth), 0
    pred["home_team_id"] = pred["home_team_id"].astype(int)
    pred = pred[pred["model"] == str(model_choice).lower()]
    if pred.empty:
        return float(default_halfwidth), 0

    actual = actual.copy()
    actual["GAME_ID"] = actual["GAME_ID"].astype(str)
    actual["TEAM_ID"] = pd.to_numeric(actual["TEAM_ID"], errors="coerce")
    actual["WIN"] = pd.to_numeric(actual["WIN"], errors="coerce")
    actual = actual.dropna(subset=["TEAM_ID", "WIN"])
    if actual.empty:
        return float(default_halfwidth), 0
    actual["TEAM_ID"] = actual["TEAM_ID"].astype(int)

    merged = pred.merge(
        actual.rename(columns={"GAME_ID": "game_id", "TEAM_ID": "home_team_id", "WIN": "actual_home_win"}),
        how="inner",
        on=["game_id", "home_team_id"],
    )
    merged = merged.dropna(subset=["actual_home_win"])
    if merged.empty:
        return float(default_halfwidth), 0
    y_true = pd.to_numeric(merged["actual_home_win"], errors="coerce").fillna(0.0).clip(0.0, 1.0)
    y_prob = pd.to_numeric(merged["home_win_probability"], errors="coerce").fillna(0.5).clip(0.001, 0.999)
    abs_err = (y_true - y_prob).abs()
    if abs_err.empty:
        return float(default_halfwidth), 0
    q = float(abs_err.quantile(0.80))
    q = float(max(0.03, min(0.35, q)))
    return q, int(len(abs_err))


def _confidence_drivers(home_prob: float, away_prob: float, availability_status: Dict[str, object], model_spread_std: float = 0.0):
    drivers = []
    edge = abs(float(home_prob) - float(away_prob))
    drivers.append({
        "factor": "model_edge_strength",
        "impact": "positive" if edge >= 0.08 else "neutral",
        "detail": f"home-away probability gap={edge:.3f}",
    })

    monitoring = _load_monitoring_report()
    drift_status = (monitoring.get("drift") or {}).get("status")
    if drift_status in {"high_drift", "moderate_drift"}:
        drivers.append({
            "factor": "data_drift",
            "impact": "negative",
            "detail": f"monitoring drift status={drift_status}",
        })
    else:
        drivers.append({
            "factor": "data_drift",
            "impact": "neutral",
            "detail": f"monitoring drift status={drift_status or 'unknown'}",
        })

    if availability_status.get("is_stale") or availability_status.get("is_empty"):
        drivers.append({
            "factor": "availability_freshness",
            "impact": "negative",
            "detail": availability_status.get("warning") or "availability stale/empty",
        })
    else:
        drivers.append({
            "factor": "availability_freshness",
            "impact": "positive",
            "detail": "availability snapshot fresh and non-empty",
        })
    drivers.append({
        "factor": "model_divergence",
        "impact": "negative" if model_spread_std >= 0.06 else ("neutral" if model_spread_std >= 0.03 else "positive"),
        "detail": f"cross-model std={float(model_spread_std):.3f}",
    })
    return drivers


def _data_quality_alerts(availability_status: Dict[str, object], monitoring_payload: Dict[str, object], schedule_source: Dict[str, object]):
    items = []
    if availability_status.get("is_empty"):
        items.append({
            "name": "availability_empty",
            "severity": "warn",
            "message": availability_status.get("warning") or "Availability snapshot is empty",
        })
    elif availability_status.get("is_stale"):
        items.append({
            "name": "availability_stale",
            "severity": "warn",
            "message": availability_status.get("warning") or "Availability snapshot is stale",
        })

    mon_alerts = (monitoring_payload.get("alerts") or {}).get("items") or []
    for a in mon_alerts:
        items.append({
            "name": a.get("name"),
            "severity": a.get("severity", "warn"),
            "message": a.get("message", ""),
        })

    source_used = schedule_source.get("source_used") if isinstance(schedule_source, dict) else None
    if source_used in {"retained_previous", "odds_fallback", "espn_fallback"}:
        sev = "warn" if source_used != "retained_previous" else "fail"
        items.append({
            "name": "schedule_fallback_active",
            "severity": sev,
            "message": f"Schedule source used: {source_used}",
        })

    overall = "pass"
    if any(i.get("severity") == "fail" for i in items):
        overall = "fail"
    elif any(i.get("severity") == "warn" for i in items):
        overall = "warn"
    return {"overall_status": overall, "items": items}


def _startup_required_paths():
    # Web/serve profile: only artifacts needed for team win-prob inference.
    required = [
        UPCOMING_GAMES_PATH,
        INFERENCE_FEATURES_PATH,
    ]
    if SERVE_PROFILE != "web":
        required.extend([PROCESSED_DATA_PATH, MODEL_PATH, TREE_MODEL_PATH])
    if LOAD_PLAYER_MODEL:
        required.append(PLAYER_MODEL_PATH)
    return required


def _run_startup_checks():
    missing = [p for p in _startup_required_paths() if not os.path.exists(p)]
    model_loaded = any(m is not None for m in [baseline_model, tree_model, champion_model])
    if missing or not model_loaded:
        message = (
            f"Startup checks failed. serve_profile={SERVE_PROFILE}; "
            f"load_player_model={LOAD_PLAYER_MODEL}; missing_paths={missing}; "
            f"baseline_loaded={baseline_model is not None}; "
            f"tree_loaded={tree_model is not None}; "
            f"champion_loaded={champion_model is not None}; "
            f"player_loaded={player_projection_artifact is not None}"
        )
        if STRICT_STARTUP_CHECKS:
            raise RuntimeError(message)
        print(f"Warning: {message}")


def _refresh_upcoming_games():
    from scripts.fetch_schedule import fetch_upcoming_schedule
    from scripts.build_inference_features import main as build_inference_features_main

    print(f"Startup: fetching upcoming games (days_ahead={STARTUP_SCHEDULE_DAYS})...", flush=True)
    schedule = fetch_upcoming_schedule(days_ahead=STARTUP_SCHEDULE_DAYS)
    print(f"Startup: schedule refresh wrote {len(schedule)} upcoming game(s)", flush=True)
    build_inference_features_main()


def _on_data_synced():
    _OPPONENT_FACTOR_CACHE.clear()


# Artifact paths above are relative to the working directory, so releases are pulled there too.
artifact_sync = ArtifactSync(
    dest_root=Path.cwd(),
    on_models_changed=_load_models,
    on_data_changed=_on_data_synced,
)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    await asyncio.to_thread(prediction_store.init_store)
    if artifact_sync_enabled():
        await asyncio.to_thread(artifact_sync.sync_once)
        _run_startup_checks()
        artifact_sync.start()
        try:
            yield
        finally:
            await artifact_sync.stop()
        return

    _run_startup_checks()
    if REFRESH_SCHEDULE_ON_STARTUP:
        try:
            _refresh_upcoming_games()
        except Exception as exc:
            print(f"Warning: startup upcoming-games refresh failed: {exc}", flush=True)
    yield


app.router.lifespan_context = _lifespan


@app.get('/')
def root():
    return {
        'service': app.title,
        'status': 'ok',
    }


_MODEL_LABELS = {
    'logistic_baseline': 'Logistic baseline',
    'xgb_tree_model': 'Gradient-boosted trees',
}


def _model_label(model) -> str:
    name = str(model.get('model_name') if game_model.is_game_model(model) else '') or ''
    if name in _MODEL_LABELS:
        return _MODEL_LABELS[name]
    if name.startswith('automl_'):
        return f"AutoML ({name[len('automl_'):].replace('_', ' ')})"
    return name.replace('_', ' ').capitalize() or 'Team model'


def _model_catalog() -> dict:
    """What each picker entry really is. A champion that was promoted from the baseline is the same
    model, so it is marked ``same_as`` instead of being offered as a third, different choice."""
    entries, first_seen = [], {}
    for choice, model in (('champion', champion_model), ('baseline', baseline_model), ('tree', tree_model)):
        if model is None:
            continue
        identity = _model_identity(model)
        entry = {
            'id': choice,
            'model_name': model.get('model_name') if game_model.is_game_model(model) else None,
            'label': _model_label(model),
            'calibration': (model.get('calibration') or {}).get('method') if game_model.is_game_model(model) else None,
            'trained_at': model.get('trained_at') if game_model.is_game_model(model) else None,
            'same_as': first_seen.get(identity),
        }
        first_seen.setdefault(identity, choice)
        entries.append(entry)
    return {'default': DEFAULT_TEAM_MODEL, 'models': entries}


@app.get('/models')
def list_models():
    return _model_catalog()


@app.get('/health')
def health(request: Request):
    # Public callers (uptime monitors, the web client's warm-up ping) only need liveness.
    # Versions, sync errors and storage details need the admin token on the web profile.
    if not can_see_diagnostics(request):
        return {'status': 'ok'}
    pipeline = _load_pipeline_status()
    return {
        'status': 'ok',
        'serve_profile': SERVE_PROFILE,
        'load_player_model': LOAD_PLAYER_MODEL,
        'default_team_model': DEFAULT_TEAM_MODEL,
        'tree_probability_temperature': tree_probability_temperature,
        'team_models_loaded': {
            'baseline': baseline_model is not None,
            'tree': tree_model is not None,
            'champion': champion_model is not None,
        },
        'player_projection_model_loaded': player_projection_artifact is not None,
        'pipeline_status_available': bool(pipeline.get("available", False)),
        'pipeline_last_run_id': pipeline.get("run_id"),
        'pipeline_last_status': pipeline.get("status"),
        **artifact_sync.status(),
        **prediction_store.status(),
    }


@app.get('/sample-features', dependencies=[Depends(require_diagnostics)])
def sample_features():
    if not os.path.exists(PROCESSED_DATA_PATH):
        raise HTTPException(status_code=404, detail='Processed dataset not found')
    df = read_csv_cached(PROCESSED_DATA_PATH, nrows=1)
    if df.empty:
        raise HTTPException(status_code=404, detail='Processed dataset is empty')
    # Empty CSV cells are NaN, which JSON cannot encode (this was the 500). Send them as null.
    row = df.astype(object).where(pd.notna(df), None).iloc[0].to_dict()
    return {'sample': row}


@app.get('/features', dependencies=[Depends(require_diagnostics)])
def features():
    baseline_features = _model_feature_names(baseline_model)
    tree_features = _model_feature_names(tree_model)
    processed_numeric = _processed_numeric_features()
    upcoming_count = 0
    try:
        upcoming_count = len(_load_upcoming_games_df())
    except Exception:
        upcoming_count = 0

    return {
        'serve_profile': SERVE_PROFILE,
        'load_player_model': LOAD_PLAYER_MODEL,
        'baseline_model_loaded': baseline_model is not None,
        'tree_model_loaded': tree_model is not None,
        'champion_model_loaded': champion_model is not None,
        'player_projection_model_loaded': player_projection_artifact is not None,
        'player_projection_mode': (
            'model' if player_projection_artifact is not None else 'heuristic_or_disabled'
        ),
        'upcoming_games_count': int(upcoming_count),
        'inference_features_available': os.path.exists(INFERENCE_FEATURES_PATH),
        'baseline_features': baseline_features,
        'tree_features': tree_features,
        'processed_numeric_features': processed_numeric,
        'monitoring_report_available': os.path.exists(MONITORING_REPORT_PATH),
        'prediction_quality_report_available': os.path.exists(PREDICTION_QUALITY_REPORT_PATH),
        'schedule_source_status_available': os.path.exists(SCHEDULE_SOURCE_STATUS_PATH),
        'pipeline_status_available': os.path.exists(PIPELINE_STATUS_PATH),
    }


@app.get('/monitoring', dependencies=[Depends(require_diagnostics)])
def monitoring():
    return _load_monitoring_report()


@app.get('/prediction-quality', dependencies=[Depends(require_diagnostics)])
def prediction_quality():
    return _load_prediction_quality_report()


@app.get('/pipeline-status', dependencies=[Depends(require_diagnostics)])
def pipeline_status():
    return _load_pipeline_status()


@app.get('/upcoming-games')
def upcoming_games(limit: int = 50):
    limit = max(1, min(int(limit), 300))
    return {'games': _upcoming_games_payload(limit=limit)}


NEWS_SNAPSHOT_PATH = os.path.join('data', 'raw', 'news_latest.json')


def _load_news_snapshot() -> dict:
    """Headlines written by scripts/fetch_news.py during Data refresh and synced from R2."""
    empty = {"generated_at_utc": None, "source": None, "items": [], "available": False}
    if not os.path.exists(NEWS_SNAPSHOT_PATH):
        return empty
    try:
        with open(NEWS_SNAPSHOT_PATH, encoding='utf-8') as fh:
            payload = json.load(fh)
    except Exception:
        return empty
    if not isinstance(payload, dict):
        return empty
    items = []
    for item in payload.get('items') or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get('title') or '').strip()
        url = str(item.get('url') or '').strip()
        if not title or not url.startswith(('http://', 'https://')):
            continue
        items.append({
            'id': str(item.get('id') or f'news-{len(items) + 1}'),
            'title': title,
            'url': url,
            'source': item.get('source'),
            'published_at_utc': item.get('published_at_utc'),
            'team_abbr': item.get('team_abbr'),
        })
    return {
        'generated_at_utc': payload.get('generated_at_utc'),
        'source': payload.get('source'),
        'items': items,
        'available': bool(items),
    }


@app.get('/news')
def news():
    """Latest NBA headlines snapshot. Never fetches upstream; the Data refresh workflow updates it."""
    return _load_news_snapshot()


@app.get('/standings')
def standings(conference: str = 'all'):
    """Live NBA standings from ESPN public API (cached ~5–15 min)."""
    try:
        return get_standings(conference=conference)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f'Standings upstream failed: {exc}') from exc


@app.get('/games/live/{event_id}/boxscore')
def games_live_boxscore(event_id: str):
    """
    Live / final box-score rows for one ESPN event (companion to /games/live).
    """
    try:
        return get_live_boxscore(event_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f'Live boxscore unavailable: {exc}') from exc


@app.get('/games/live')
def games_live(date: Optional[str] = None):
    """
    Live / final / scheduled scoreboard from ESPN public API.
    Cached ~2 minutes. Maps to prediction game ids when possible.
    """
    try:
        return get_live_games(date=date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f'Live scores upstream failed: {exc}') from exc


@app.get('/players/{player_id}/photo')
def player_photo(player_id: int):
    """Resolve NBA CDN headshot URL for a PERSON_ID (no Google)."""
    try:
        return resolve_player_photo(player_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post('/predict', dependencies=[Depends(enforce_predict_rate_limit)])
def predict(request: PredictionRequest):
    raise HTTPException(
        status_code=410,
        detail="Direct feature-vector prediction is disabled in production mode. Use POST /predict/team for future scheduled games."
    )


@app.get('/predict/sample', dependencies=[Depends(enforce_predict_rate_limit)])
def predict_sample(model: Optional[str] = None):
    upcoming = _load_upcoming_games_df().sort_values('GAME_DATE')
    sample_game = upcoming.iloc[0]
    req = TeamPredictionRequest(
        home_team_id=int(sample_game['HOME_TEAM_ID']),
        away_team_id=int(sample_game['AWAY_TEAM_ID']),
        game_id=str(sample_game['GAME_ID']),
        model=model,
        include_player_projection=False,
    )
    return predict_team(req)


# --- Bounded, cached player projections and headlines -------------------------------------
# POST /predict/team must always answer. Player projections and headlines run on a small pool
# with a time budget; if the budget runs out the team probability is returned with a
# "pending" projection block, and the finished result lands in the cache for the next request.
PLAYER_PROJECTION_TIMEOUT_SECONDS = float(os.environ.get("PLAYER_PROJECTION_TIMEOUT_SECONDS", "15"))
PLAYER_PROJECTION_CACHE_SECONDS = float(os.environ.get("PLAYER_PROJECTION_CACHE_SECONDS", "900"))
HEADLINES_TIMEOUT_SECONDS = float(os.environ.get("HEADLINES_TIMEOUT_SECONDS", "7"))
HEADLINES_CACHE_SECONDS = float(os.environ.get("HEADLINES_CACHE_SECONDS", "900"))
_PROJECTION_POOL = ThreadPoolExecutor(
    max_workers=max(1, int(os.environ.get("PLAYER_PROJECTION_WORKERS", "2"))),
    thread_name_prefix="player-projection",
)
_HEADLINE_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="headlines")
_inflight_lock = threading.Lock()
_inflight_projections: Dict[str, Future] = {}


def _projection_cache_key(home_team_id: int, away_team_id: int, game_id: str, game_date) -> str:
    version = frame_cache.data_signature(
        PLAYERS_RAW_PATH, PLAYER_LOGS_PATH, PROCESSED_DATA_PATH, INJURIES_LATEST_PATH, INJURIES_RAW_PATH,
    )
    return f"projection:{game_id}:{home_team_id}:{away_team_id}:{game_date}:{id(player_projection_artifact)}:{version}"


def _compute_projected_player_performance(home_team_id, away_team_id, home_row, away_row, game_date):
    return {
        'home': _merged_player_projection_for_team(
            home_team_id, home_row, game_date=game_date, opponent_team_id=away_team_id,
        ),
        'away': _merged_player_projection_for_team(
            away_team_id, away_row, game_date=game_date, opponent_team_id=home_team_id,
        ),
    }


def _projection_placeholder(status: str, note: str):
    block = {
        'players': [],
        'projection_status': status,
        'projection_method': 'Player projections were not included in this response.',
        'coverage_note': note,
        'player_model_loaded': player_projection_artifact is not None,
    }
    return {'home': dict(block), 'away': dict(block)}


def _begin_projected_player_performance(home_team_id, away_team_id, home_row, away_row, game_id, game_date):
    """Return (cached_payload, None) or (None, Future). Never waits."""
    key = _projection_cache_key(home_team_id, away_team_id, game_id, game_date)
    cached = CACHE.get(key)
    if cached is not None:
        return cached, None

    with _inflight_lock:
        future = _inflight_projections.get(key)
        if future is None:
            future = _PROJECTION_POOL.submit(
                _compute_projected_player_performance,
                home_team_id, away_team_id, home_row, away_row, game_date,
            )
            _inflight_projections[key] = future

            def _finish(done: Future, cache_key=key):
                with _inflight_lock:
                    _inflight_projections.pop(cache_key, None)
                if not done.cancelled() and done.exception() is None:
                    CACHE.set(cache_key, done.result(), PLAYER_PROJECTION_CACHE_SECONDS)

            future.add_done_callback(_finish)
    return None, future


def _projected_player_performance(home_team_id, away_team_id, home_row, away_row, game_id, game_date):
    """Return (payload, status) where status is ready | pending | error. Never blocks past the budget."""
    cached, future = _begin_projected_player_performance(
        home_team_id, away_team_id, home_row, away_row, game_id, game_date,
    )
    if cached is not None:
        return cached, 'ready'
    try:
        return future.result(timeout=PLAYER_PROJECTION_TIMEOUT_SECONDS), 'ready'
    except FuturesTimeoutError:
        return _projection_placeholder(
            'pending',
            'Player projections are still being computed. Retry in a few seconds.',
        ), 'pending'
    except Exception as exc:
        print(f"Warning: player projection failed: {exc!r}", flush=True)
        return _projection_placeholder('error', 'Player projections are unavailable right now.'), 'error'


def _projection_summary(projections: dict, home_prob: float) -> dict:
    """Projected score split. It follows the win probability by construction (see projection_math)."""
    home_totals = (projections.get('home') or {}).get('totals') or {}
    away_totals = (projections.get('away') or {}).get('totals') or {}
    if not home_totals or not away_totals:
        return {}
    home_pts = float(home_totals.get('points', 0.0))
    away_pts = float(away_totals.get('points', 0.0))
    return {
        'home_points': home_pts,
        'away_points': away_pts,
        'projected_margin': home_pts - away_pts,
        'margin_basis': 'win_probability',
        'margin_consistent_with_win_probability': (home_pts - away_pts) * (float(home_prob) - 0.5) >= 0,
    }


def _headlines_key(home_name: str, away_name: str) -> str:
    return f"headlines:{away_name}@{home_name}"


def _start_headlines(home_name: str, away_name: str):
    """Cached list, or a Future for the RSS fetch so it overlaps the projection work."""
    cached = CACHE.get(_headlines_key(home_name, away_name))
    if cached is not None:
        return cached
    return _HEADLINE_POOL.submit(_fetch_game_headlines, home_name, away_name, 5)


def _finish_headlines(handle, home_name: str, away_name: str):
    if not isinstance(handle, Future):
        return handle
    key = _headlines_key(home_name, away_name)

    def _store(done: Future):
        if not done.cancelled() and done.exception() is None:
            items = done.result()
            CACHE.set(key, items, HEADLINES_CACHE_SECONDS if items else 120)

    handle.add_done_callback(_store)
    try:
        return handle.result(timeout=HEADLINES_TIMEOUT_SECONDS)
    except Exception:
        # Timed out or failed: answer without headlines; a late success still fills the cache.
        return []


def _score_matchup(model_choice: str, model, home_row, away_row, home_team_id: int, away_team_id: int) -> dict:
    """P(home win) for one game, from either model generation.

    Game models (kind=game_win_probability) score the game once from home-minus-away features and are
    calibrated, so away = 1 - home. Legacy team-row models score each team separately and the two
    estimates are renormalized; they stay supported until the retrain publishes game models.
    """
    injury_home = _current_team_injury_impact(home_team_id)
    injury_away = _current_team_injury_impact(away_team_id)
    if game_model.is_game_model(model):
        columns = game_model.assert_leak_free(model['feature_columns'], context=f"{model_choice} at serve time")
        features = game_model.game_features_from_rows(home_row, away_row, columns)
        X = pd.DataFrame([features])
        raw = float(game_model.raw_probability(model, X)[0])
        home_prob = float(np.clip(game_model.predict_home_win(model, X)[0], 1e-4, 1 - 1e-4))
        calibration = model.get('calibration') or {}
        return {
            'home_prob': home_prob, 'away_prob': 1.0 - home_prob, 'raw_home': raw, 'raw_away': 1.0 - raw,
            'method': 'single_game_model', 'features': features,
            'calibration': {'method': calibration.get('method'), 'split': (model.get('split') or {}).get('calibration')},
            'note': (
                f"One {calibration.get('method', 'uncalibrated')}-calibrated home-win probability from "
                f"{model.get('model_name')} on home-minus-away form and each side's rest; away = 1 - home."
            ),
            'injury_home': injury_home, 'injury_away': injury_away,
        }
    home_features = _model_features_from_team_row(
        model=model, team_row=home_row, team_id=home_team_id,
        home_team_id=home_team_id, away_team_id=away_team_id, is_home=True,
    )
    away_features = _model_features_from_team_row(
        model=model, team_row=away_row, team_id=away_team_id,
        home_team_id=home_team_id, away_team_id=away_team_id, is_home=False,
    )
    home_raw = float(_predict_from_features(model_choice, home_features)['probability'])
    away_raw = float(_predict_from_features(model_choice, away_features)['probability'])
    normalizer = home_raw + away_raw
    home_prob = home_raw / normalizer if normalizer > 0 else home_raw
    return {
        'home_prob': home_prob, 'away_prob': 1.0 - home_prob, 'raw_home': home_raw, 'raw_away': away_raw,
        'method': 'normalized_team_models', 'home_features': home_features, 'away_features': away_features,
        'note': 'Normalized from independent team-win estimates to enforce home+away=1.0 (legacy team-row model).',
        'injury_home': injury_home, 'injury_away': injury_away,
    }


def _matchup_explanation(model_choice: str, model, scored: dict, top_n: int = 10):
    """(home, away) explanation blocks. For a game model the away block mirrors the home one."""
    if scored['method'] == 'single_game_model':
        try:
            home = game_model.explain(model, scored['features'], top_n=top_n)
        except Exception as exc:
            home = {'available': False, 'detail': f'Explanation failed: {exc}'}
        return home, game_model.mirror_explanation(home)
    return (
        _prediction_explanation(model_choice, model, scored['home_features'], top_n=top_n),
        _prediction_explanation(model_choice, model, scored['away_features'], top_n=top_n),
    )



# --- Slate batch: one request for the Top Predictions widget -----------------------------
# Scores every upcoming game once, shares the loaded feature frame, skips headlines and
# the prediction log, and waits a single short budget for player projections so the
# home page does not fan out N /predict/team calls.
SLATE_PROJECTION_TIMEOUT_SECONDS = float(os.environ.get("SLATE_PROJECTION_TIMEOUT_SECONDS", "8"))
SLATE_CACHE_SECONDS = float(os.environ.get("SLATE_CACHE_SECONDS", "120"))


def _team_abbr_from_id(team_id, fallback=None):
    try:
        profile = find_team_profile(team_id=int(team_id))
    except Exception:
        profile = None
    if profile and profile.get('abbreviation'):
        return str(profile['abbreviation'])
    return fallback


def _enrich_slate_recommendation(rec, game, home_team_id, away_team_id):
    if not rec:
        return None
    out = dict(rec)
    side = str(out.get('team_side') or '')
    if side == 'home':
        team_id = int(home_team_id)
        fallback = game.get('home_team_abbr')
    elif side == 'away':
        team_id = int(away_team_id)
        fallback = game.get('away_team_abbr')
    else:
        team_id = None
        fallback = None
    out['team_id'] = team_id
    out['team_abbr'] = _team_abbr_from_id(team_id, fallback) if team_id is not None else fallback
    out['game_id'] = str(game['game_id'])
    out['home_team_id'] = int(home_team_id)
    out['away_team_id'] = int(away_team_id)
    return out


def _slate_score_game(game, model_choice, model, inference_df):
    """Compact prediction for one slate row, or None if features are missing."""
    home_team_id = int(game['home_team_id'])
    away_team_id = int(game['away_team_id'])
    game_id = str(game['game_id'])
    home_row = _inference_team_row(inference_df, game_id, home_team_id)
    away_row = _inference_team_row(inference_df, game_id, away_team_id)
    if home_row is None or away_row is None:
        return None
    try:
        scored = _score_matchup(model_choice, model, home_row, away_row, home_team_id, away_team_id)
    except Exception as exc:
        print(f"Warning: slate score failed for GAME_ID={game_id}: {exc!r}", flush=True)
        return None
    home_prob, away_prob = scored['home_prob'], scored['away_prob']
    home_abbr = game.get('home_team_abbr') or _team_abbr_from_id(home_team_id)
    away_abbr = game.get('away_team_abbr') or _team_abbr_from_id(away_team_id)
    entry = {
        'game_id': game_id,
        'game_date': game.get('game_date'),
        'home_team_id': home_team_id,
        'away_team_id': away_team_id,
        'home_team_abbr': home_abbr,
        'away_team_abbr': away_abbr,
        'home_win_probability': round(float(home_prob), 6),
        'away_win_probability': round(float(away_prob), 6),
        'home_fair_moneyline': _american_price_from_probability(home_prob),
        'away_fair_moneyline': _american_price_from_probability(away_prob),
        'model': model_choice,
        'projection_status': 'pending',
        'projection_summary': None,
        'top_recommendation': None,
        '_home_row': home_row,
        '_away_row': away_row,
    }
    return entry


def _attach_slate_projections(entries, timeout_seconds):
    started = []
    for entry in entries:
        cached, future = _begin_projected_player_performance(
            entry['home_team_id'], entry['away_team_id'],
            entry['_home_row'], entry['_away_row'],
            entry['game_id'], entry.get('game_date'),
        )
        started.append((entry, cached, future))
    pending = [fut for _, cached, fut in started if fut is not None]
    if pending and timeout_seconds > 0:
        futures_wait(pending, timeout=timeout_seconds)
    for entry, cached, future in started:
        payload, status = None, 'pending'
        if cached is not None:
            payload, status = cached, 'ready'
        elif future is not None and future.done():
            exc = future.exception()
            if exc is None:
                payload, status = future.result(), 'ready'
            else:
                print(f"Warning: slate projection failed for GAME_ID={entry['game_id']}: {exc!r}", flush=True)
                payload, status = None, 'error'
        entry['projection_status'] = status
        if status == 'ready' and payload:
            summary = _projection_summary(payload, entry['home_win_probability'])
            entry['projection_summary'] = summary or None
            entry['top_recommendation'] = _enrich_slate_recommendation(
                _top_stat_recommendation(payload), entry, entry['home_team_id'], entry['away_team_id'],
            )
        entry.pop('_home_row', None)
        entry.pop('_away_row', None)


@app.get('/predict/slate', dependencies=[Depends(enforce_predict_rate_limit)])
def predict_slate(model: Optional[str] = None, limit: int = 20):
    """Batch predictions for the home-page Top Predictions widget.

    One feature-frame load, no headlines, no prediction-log writes. Games whose
    inference features are missing are skipped. Player projections share one
    short time budget; recommendations and projected totals are omitted when
    they are not ready rather than invented.
    """
    limit = max(1, min(int(limit), 50))
    model_choice, model_obj = _resolve_model(model or DEFAULT_TEAM_MODEL)
    signature = frame_cache.data_signature(INFERENCE_FEATURES_PATH, UPCOMING_GAMES_PATH)
    cache_key = f"predict-slate:{model_choice}:{limit}:{signature}:{id(model_obj)}"
    cached = CACHE.get(cache_key)
    if cached is not None:
        return cached

    games = _upcoming_games_payload(limit=limit)
    inference_df = _load_inference_features_df()
    entries = []
    skipped = 0
    for game in games:
        entry = _slate_score_game(game, model_choice, model_obj, inference_df)
        if entry is None:
            skipped += 1
            continue
        entries.append(entry)
    _attach_slate_projections(entries, SLATE_PROJECTION_TIMEOUT_SECONDS)
    payload = {
        'model': model_choice,
        'model_label': _model_label(model_obj),
        'games': entries,
        'skipped': skipped,
        'logged': False,
    }
    CACHE.set(cache_key, payload, SLATE_CACHE_SECONDS)
    return payload


@app.post('/predict/team', dependencies=[Depends(enforce_predict_rate_limit)])
def predict_team(request: TeamPredictionRequest):
    if request.home_team_id == request.away_team_id:
        raise HTTPException(status_code=400, detail='home_team_id and away_team_id must be different')

    model_choice, model = _resolve_model(request.model or DEFAULT_TEAM_MODEL)
    upcoming_game = _resolve_upcoming_match(
        home_team_id=request.home_team_id,
        away_team_id=request.away_team_id,
        game_id=request.game_id,
    )
    resolved_game_id = str(upcoming_game['GAME_ID'])
    inference_df = _load_inference_features_df()
    availability_status = _availability_quality_status()

    home_row = _inference_team_row(inference_df, resolved_game_id, request.home_team_id)
    away_row = _inference_team_row(inference_df, resolved_game_id, request.away_team_id)
    if home_row is None or away_row is None:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Inference features missing for GAME_ID={resolved_game_id}. "
                "Run scripts/build_inference_features.py (or scripts/update_pipeline.py) to generate future-game features."
            ),
        )

    scored = _score_matchup(model_choice, model, home_row, away_row, request.home_team_id, request.away_team_id)
    home_prob, away_prob = scored['home_prob'], scored['away_prob']

    probability_report = {
        'model': model_choice,
        'home_win_probability': round(home_prob, 6),
        'away_win_probability': round(away_prob, 6),
        'home_fair_moneyline': _american_price_from_probability(home_prob),
        'away_fair_moneyline': _american_price_from_probability(away_prob),
        'raw_home_probability': round(scored['raw_home'], 6),
        'raw_away_probability': round(scored['raw_away'], 6),
        'probability_method': scored['method'],
        'calculation_note': scored['note'],
        'model_label': _model_label(model),
    }
    if scored.get('calibration'):
        probability_report['calibration'] = scored['calibration']
    probability_report.update(_team_probability_interval(home_prob, request, resolved_game_id, model=model, scored=scored))
    explain_home, explain_away = _matchup_explanation(model_choice, model, scored)
    monitoring_payload = _load_monitoring_report()
    schedule_source = _load_schedule_source_status()

    response = {
        'game': {
            'home_team_id': request.home_team_id,
            'away_team_id': request.away_team_id,
            'game_id': resolved_game_id,
            'home_team_name': _team_name_from_id(request.home_team_id, str(home_row.get('TEAM_NAME', 'Home Team'))),
            'away_team_name': _team_name_from_id(request.away_team_id, str(away_row.get('TEAM_NAME', 'Away Team'))),
            'game_date': str(pd.to_datetime(upcoming_game.get('GAME_DATE'), errors='coerce').date()),
            **_feature_vintage(home_row, away_row),
            'source': 'upcoming_schedule',
        },
        'roster': _roster_freshness([request.home_team_id, request.away_team_id]),
        'probability_report': probability_report,
        'explainability': {
            'home': explain_home,
            'away': explain_away,
        },
        'feature_snapshot': {
            'home': {
                'pts_last10': _safe_float(home_row.get('pts_last10', 0.0)),
                'reb_last10': _safe_float(home_row.get('reb_last10', 0.0)),
                'ast_last10': _safe_float(home_row.get('ast_last10', 0.0)),
                'rest_days': _safe_float(home_row.get('REST_DAYS', 0.0)),
                'injury_impact': _safe_float(scored['injury_home']),
                'fatigue_index': _safe_float(home_row.get('fatigue_index', 0.0)),
            },
            'away': {
                'pts_last10': _safe_float(away_row.get('pts_last10', 0.0)),
                'reb_last10': _safe_float(away_row.get('reb_last10', 0.0)),
                'ast_last10': _safe_float(away_row.get('ast_last10', 0.0)),
                'rest_days': _safe_float(away_row.get('REST_DAYS', 0.0)),
                'injury_impact': _safe_float(scored['injury_away']),
                'fatigue_index': _safe_float(away_row.get('fatigue_index', 0.0)),
            }
        },
        'data_quality': {
            'availability': availability_status,
            'monitoring_alerts': (monitoring_payload.get("alerts") or {}),
            'schedule_source': schedule_source,
            'alerts': _data_quality_alerts(availability_status, monitoring_payload, schedule_source),
        },
    }

    response['roster_as_of_utc'] = response['roster']['roster_as_of_utc']
    response['roster_status'] = response['roster']['roster_status']

    home_name = response["game"].get("home_team_name", "")
    away_name = response["game"].get("away_team_name", "")
    # Start headlines first so the network fetch overlaps the projection CPU work.
    headlines_handle = _start_headlines(home_name, away_name) if request.include_headlines else []

    if request.include_player_projection:
        projections, projection_status = _projected_player_performance(
            request.home_team_id,
            request.away_team_id,
            home_row,
            away_row,
            resolved_game_id,
            upcoming_game.get('GAME_DATE'),
        )
        projections = projection_math.align_to_win_probability(projections, home_prob)
        response['projected_player_performance'] = projections
        if projection_status == 'ready' and any(
            (projections.get(side) or {}).get('projection_status') == 'degraded' for side in ('home', 'away')
        ):
            projection_status = 'degraded'
        response['projection_status'] = projection_status
        response['projection_summary'] = _projection_summary(projections, home_prob)

    headlines = _finish_headlines(headlines_handle, home_name, away_name)
    top_rec = _top_stat_recommendation(response.get("projected_player_performance", {}))
    if top_rec and (availability_status.get("is_stale") or availability_status.get("is_empty")):
        prior = float(top_rec.get("confidence_pct", 0.0))
        penalized = max(50.0, prior - 8.0)
        top_rec["confidence_pct"] = round(penalized, 1)
        top_rec["reason"] = (
            f"{top_rec.get('reason', '')} Availability freshness penalty applied due to stale/empty injury snapshot."
        ).strip()
    response["advisory"] = {
        "narrative": _advisory_narrative(response["game"], probability_report, top_rec, headlines),
        "top_recommendation": top_rec,
        "recent_headlines": headlines,
        "confidence_drivers": _confidence_drivers(
            home_prob,
            away_prob,
            availability_status,
            model_spread_std=float(probability_report.get("model_spread_std", 0.0)),
        ),
    }

    if not request.log_prediction:
        return response

    prediction_store.append_prediction({
        "predicted_at_utc": datetime.now(timezone.utc).isoformat(),
        "game_id": resolved_game_id,
        "game_date": response["game"].get("game_date"),
        "model": model_choice,
        "home_team_id": int(request.home_team_id),
        "away_team_id": int(request.away_team_id),
        "home_win_probability": float(probability_report["home_win_probability"]),
        "away_win_probability": float(probability_report["away_win_probability"]),
        "availability_rows": int(availability_status.get("rows", 0) or 0),
        "availability_age_hours": availability_status.get("age_hours"),
        "availability_is_stale": bool(availability_status.get("is_stale", True)),
        "availability_is_empty": bool(availability_status.get("is_empty", True)),
    })

    return response
