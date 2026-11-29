"""Live / final / scheduled NBA scores via ESPN public scoreboard."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from api.services.espn_common import espn_get, normalize_team_abbr, resolve_team
from api.services.ttl_cache import CACHE

LIVE_SCORES_PROVIDER = os.environ.get("LIVE_SCORES_PROVIDER", "espn").strip().lower()
LIVE_SCORES_TTL_SECONDS = float(os.environ.get("LIVE_SCORES_TTL_SECONDS", "120"))  # 2 min
ESPN_SCOREBOARD_URL = os.environ.get(
    "ESPN_SCOREBOARD_URL",
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
)
UPCOMING_GAMES_PATH = os.path.join("data", "raw", "upcoming_games.csv")


def _map_status(status_block: dict) -> str:
    type_info = (status_block or {}).get("type") or {}
    state = str(type_info.get("state") or "").lower()
    name = str(type_info.get("name") or "").upper()
    if state == "in" or "IN_PROGRESS" in name or name == "STATUS_HALFTIME":
        return "live"
    if state == "post" or type_info.get("completed") is True or "FINAL" in name:
        return "final"
    return "scheduled"


def _competitor_sides(competitors: List[dict]) -> Tuple[Optional[dict], Optional[dict]]:
    home = None
    away = None
    for comp in competitors or []:
        side = str(comp.get("homeAway") or "").lower()
        if side == "home":
            home = comp
        elif side == "away":
            away = comp
    return home, away


def _team_fields(comp: Optional[dict]) -> Dict[str, Any]:
    if not comp:
        return {
            "team_id": None,
            "abbrev": None,
            "name": None,
            "score": None,
        }
    team = comp.get("team") or {}
    raw_abbr = team.get("abbreviation")
    abbr = normalize_team_abbr(raw_abbr)
    profile = resolve_team(abbr=abbr, team_name=team.get("displayName") or team.get("name"))
    score_raw = comp.get("score")
    try:
        score = int(score_raw) if score_raw is not None and str(score_raw).strip() != "" else None
    except Exception:
        score = None
    return {
        "team_id": int(profile["team_id"]) if profile and profile.get("team_id") is not None else None,
        "abbrev": (profile.get("abbreviation") if profile else abbr) or raw_abbr,
        "name": (profile.get("name") if profile else None) or team.get("displayName") or team.get("name"),
        "score": score,
    }


def _load_upcoming_index() -> List[Dict[str, Any]]:
    if not os.path.exists(UPCOMING_GAMES_PATH):
        return []
    try:
        df = pd.read_csv(UPCOMING_GAMES_PATH)
    except Exception:
        return []
    if df.empty:
        return []
    required = {"GAME_ID", "GAME_DATE", "HOME_TEAM_ID", "AWAY_TEAM_ID"}
    if not required.issubset(df.columns):
        return []
    df = df.copy()
    df["GAME_DATE"] = pd.to_datetime(df["GAME_DATE"], errors="coerce")
    df["HOME_TEAM_ID"] = pd.to_numeric(df["HOME_TEAM_ID"], errors="coerce")
    df["AWAY_TEAM_ID"] = pd.to_numeric(df["AWAY_TEAM_ID"], errors="coerce")
    df = df.dropna(subset=["GAME_DATE", "HOME_TEAM_ID", "AWAY_TEAM_ID"])
    rows = []
    for _, row in df.iterrows():
        rows.append({
            "game_id": str(row["GAME_ID"]),
            "game_date": row["GAME_DATE"].date().isoformat() if pd.notna(row["GAME_DATE"]) else None,
            "home_team_id": int(row["HOME_TEAM_ID"]),
            "away_team_id": int(row["AWAY_TEAM_ID"]),
        })
    return rows


def _match_prediction_game_id(
    upcoming: List[Dict[str, Any]],
    home_team_id: Optional[int],
    away_team_id: Optional[int],
    game_date: Optional[str],
    espn_event_id: str,
) -> Optional[str]:
    # Exact ESPN id already present in upcoming (espn_fallback schedule).
    for row in upcoming:
        if str(row.get("game_id")) == str(espn_event_id):
            return str(row["game_id"])
    if home_team_id is None or away_team_id is None:
        return None
    candidates = [
        row for row in upcoming
        if int(row["home_team_id"]) == int(home_team_id)
        and int(row["away_team_id"]) == int(away_team_id)
    ]
    if game_date:
        dated = [row for row in candidates if row.get("game_date") == game_date]
        if dated:
            return str(dated[0]["game_id"])
    if candidates:
        return str(candidates[0]["game_id"])
    return None


def _parse_event(event: dict, upcoming: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    competitions = event.get("competitions") or []
    if not competitions:
        return None
    competition = competitions[0] or {}
    status_block = competition.get("status") or event.get("status") or {}
    home_comp, away_comp = _competitor_sides(competition.get("competitors") or [])
    home = _team_fields(home_comp)
    away = _team_fields(away_comp)

    start_raw = event.get("date") or competition.get("date")
    game_date = None
    start_time = None
    if start_raw:
        try:
            dt = pd.to_datetime(start_raw, utc=True, errors="coerce")
            if pd.notna(dt):
                start_time = dt.isoformat()
                game_date = dt.date().isoformat()
        except Exception:
            pass

    espn_id = str(event.get("id") or "")
    prediction_game_id = _match_prediction_game_id(
        upcoming,
        home_team_id=home.get("team_id"),
        away_team_id=away.get("team_id"),
        game_date=game_date,
        espn_event_id=espn_id,
    )

    type_info = status_block.get("type") or {}
    period = status_block.get("period")
    try:
        period = int(period) if period is not None else None
    except Exception:
        period = None

    clock = status_block.get("displayClock")
    if clock is not None:
        clock = str(clock)

    return {
        "espn_event_id": espn_id,
        "game_id": prediction_game_id or espn_id,
        "prediction_game_id": prediction_game_id,
        "game_date": game_date,
        "start_time": start_time,
        "status": _map_status(status_block),
        "status_detail": type_info.get("shortDetail") or type_info.get("detail") or type_info.get("description"),
        "period": period,
        "clock": clock,
        "home": home,
        "away": away,
        "home_score": home.get("score"),
        "away_score": away.get("score"),
        "home_team_id": home.get("team_id"),
        "away_team_id": away.get("team_id"),
        "home_team_abbr": home.get("abbrev"),
        "away_team_abbr": away.get("abbrev"),
    }


def _fetch_espn_scoreboard(dates: Optional[str] = None) -> List[Dict[str, Any]]:
    params = {}
    if dates:
        params["dates"] = dates
    payload = espn_get(ESPN_SCOREBOARD_URL, params=params or None)
    upcoming = _load_upcoming_index()
    games: List[Dict[str, Any]] = []
    for event in payload.get("events") or []:
        parsed = _parse_event(event, upcoming)
        if parsed:
            games.append(parsed)
    return games


def get_live_games(date: Optional[str] = None) -> Dict[str, Any]:
    """
    Live scoreboard for a calendar day (YYYYMMDD or YYYY-MM-DD).
    Default: today UTC (ESPN scoreboard default when dates omitted).
    """
    if LIVE_SCORES_PROVIDER not in {"espn", "espn_public"}:
        raise RuntimeError(f"Unsupported LIVE_SCORES_PROVIDER={LIVE_SCORES_PROVIDER}")

    date_key = None
    if date:
        cleaned = str(date).strip().replace("-", "")
        if len(cleaned) != 8 or not cleaned.isdigit():
            raise ValueError("date must be YYYYMMDD or YYYY-MM-DD")
        date_key = cleaned

    cache_key = f"live_scores:espn:{date_key or 'today'}"
    games = CACHE.get(cache_key)
    if games is None:
        games = _fetch_espn_scoreboard(dates=date_key)
        CACHE.set(cache_key, games, LIVE_SCORES_TTL_SECONDS)

    live_count = sum(1 for g in games if g.get("status") == "live")
    return {
        "provider": "espn",
        "cache_ttl_seconds": LIVE_SCORES_TTL_SECONDS,
        "polled_at": datetime.now(timezone.utc).isoformat(),
        "date": date_key,
        "games": games,
        "count": len(games),
        "live_count": live_count,
    }
