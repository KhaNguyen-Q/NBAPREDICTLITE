"""Live / final box score rows via ESPN game summary (tiny companion to /games/live)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from api.services.espn_common import espn_get, normalize_team_abbr, resolve_team
from api.services.ttl_cache import CACHE

LIVE_BOX_TTL_SECONDS = float(os.environ.get("LIVE_BOX_TTL_SECONDS", "45"))
ESPN_SUMMARY_URL = os.environ.get(
    "ESPN_SUMMARY_URL",
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary",
)

# Map ESPN boxscore name → our projection-style keys for shared frontend table.
STAT_NAME_TO_KEY = {
    "MIN": "minutes",
    "PTS": "points",
    "FG": "fg",
    "3PT": "three",
    "FT": "ft",
    "REB": "rebounds",
    "OREB": "oreb",
    "DREB": "dreb",
    "AST": "assists",
    "STL": "steals",
    "BLK": "blocks",
    "TO": "turnovers",
    "PF": "fouls",
    "+/-": "plus_minus",
}


def _parse_int(value: Any) -> Optional[int]:
    try:
        if value is None or str(value).strip() == "":
            return None
        return int(str(value).strip())
    except Exception:
        return None


def _team_block(entry: dict) -> Dict[str, Any]:
    team = entry.get("team") or {}
    abbr = normalize_team_abbr(team.get("abbreviation"))
    profile = resolve_team(abbr=abbr, team_name=team.get("displayName") or team.get("name"))
    return {
        "team_id": int(profile["team_id"]) if profile and profile.get("team_id") is not None else None,
        "abbrev": (profile.get("abbreviation") if profile else abbr) or team.get("abbreviation"),
        "name": (profile.get("name") if profile else None)
        or team.get("displayName")
        or team.get("name"),
        "logo_url": (team.get("logo") if isinstance(team.get("logo"), str) else None),
    }


def _stat_map(names: List[str], values: List[Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for i, name in enumerate(names or []):
        key = STAT_NAME_TO_KEY.get(str(name).upper()) or STAT_NAME_TO_KEY.get(str(name))
        if not key:
            continue
        raw = values[i] if i < len(values) else None
        if raw is None or str(raw).strip() == "":
            continue
        text = str(raw).strip()
        if key == "plus_minus":
            try:
                out[key] = int(text.replace("+", ""))
            except Exception:
                out[key] = text
            continue
        if key in {"fg", "three", "ft"} and "-" in text:
            out[key] = text
            parts = text.split("-", 1)
            try:
                made = int(parts[0])
                attempted = int(parts[1])
                if key == "fg":
                    out["fgm"], out["fga"] = made, attempted
                elif key == "three":
                    out["fg3m"], out["fg3a"] = made, attempted
                else:
                    out["ftm"], out["fta"] = made, attempted
            except Exception:
                pass
            continue
        try:
            if "." in text:
                out[key] = float(text)
            else:
                out[key] = int(text)
        except Exception:
            out[key] = text
    return out


def _players_from_side(entry: dict) -> tuple[List[Dict[str, Any]], Dict[str, Any], Dict[str, Any]]:
    team_meta = _team_block(entry)
    groups = entry.get("statistics") or []
    if not groups:
        return [], {}, team_meta
    group = groups[0] or {}
    names = [str(n) for n in (group.get("names") or group.get("labels") or [])]
    players: List[Dict[str, Any]] = []
    for row in group.get("athletes") or []:
        athlete = row.get("athlete") or {}
        headshot = row.get("headshot") or athlete.get("headshot") or {}
        photo = headshot.get("href") if isinstance(headshot, dict) else None
        pos = athlete.get("position") or {}
        position = pos.get("abbreviation") if isinstance(pos, dict) else None
        stats = _stat_map(names, row.get("stats") or [])
        player = {
            "player_id": _parse_int(athlete.get("id")),
            "player_name": athlete.get("displayName") or athlete.get("shortName") or "Player",
            "photo_url": photo,
            "position": position,
            "jersey": athlete.get("jersey"),
            "starter": bool(row.get("starter")),
            "did_not_play": bool(row.get("didNotPlay")),
            "availability": "Out" if row.get("didNotPlay") else "Available",
            "injury_status": row.get("reason") if row.get("didNotPlay") else "Available",
            "team_id": team_meta.get("team_id"),
            "team_abbrev": team_meta.get("abbrev"),
            **stats,
        }
        # Align with projection field names used by boxScore mapper.
        if "minutes" in stats:
            player["projected_minutes"] = stats["minutes"]
        if "points" in stats:
            player["projected_points"] = stats["points"]
        if "rebounds" in stats:
            player["projected_rebounds"] = stats["rebounds"]
        if "assists" in stats:
            player["projected_assists"] = stats["assists"]
        if "steals" in stats:
            player["projected_steals"] = stats["steals"]
        if "blocks" in stats:
            player["projected_blocks"] = stats["blocks"]
        if "turnovers" in stats:
            player["projected_turnovers"] = stats["turnovers"]
        if "fouls" in stats:
            player["projected_fouls"] = stats["fouls"]
        if "plus_minus" in stats:
            player["projected_plus_minus"] = stats["plus_minus"]
        players.append(player)

    totals_vals = group.get("totals") or []
    totals = _stat_map(names, totals_vals) if totals_vals else {}
    return players, totals, team_meta


def get_live_boxscore(event_id: str) -> Dict[str, Any]:
    eid = str(event_id or "").strip()
    if not eid:
        raise ValueError("event_id is required")

    cache_key = f"live_box:espn:{eid}"
    cached = CACHE.get(cache_key)
    if cached is not None:
        return cached

    payload = espn_get(ESPN_SUMMARY_URL, params={"event": eid})
    box = payload.get("boxscore") or {}
    sides = box.get("players") or []

    home = {"team": None, "players": [], "totals": {}}
    away = {"team": None, "players": [], "totals": {}}

    header = payload.get("header") or {}
    competitions = header.get("competitions") or []
    home_away_order: Dict[str, str] = {}
    if competitions:
        for comp in (competitions[0] or {}).get("competitors") or []:
            team = comp.get("team") or {}
            abbr = normalize_team_abbr(team.get("abbreviation")) or str(team.get("abbreviation") or "")
            side = str(comp.get("homeAway") or "").lower()
            if abbr and side in {"home", "away"}:
                home_away_order[abbr.upper()] = side

    for entry in sides:
        players, totals, team_meta = _players_from_side(entry)  # type: ignore[misc]
        abbr = str(team_meta.get("abbrev") or "").upper()
        side = home_away_order.get(abbr)
        if side is None:
            # Fallback: ESPN often lists away then home in boxscore.players
            side = "away" if away["team"] is None else "home"
        bucket = home if side == "home" else away
        bucket["team"] = team_meta
        bucket["players"] = players
        bucket["totals"] = {
            **totals,
            "projected_minutes": totals.get("minutes"),
            "projected_points": totals.get("points"),
            "projected_rebounds": totals.get("rebounds"),
            "projected_assists": totals.get("assists"),
            "projected_steals": totals.get("steals"),
            "projected_blocks": totals.get("blocks"),
            "projected_turnovers": totals.get("turnovers"),
            "projected_fouls": totals.get("fouls"),
            "projected_plus_minus": totals.get("plus_minus"),
            "fg": totals.get("fg"),
            "three": totals.get("three"),
            "ft": totals.get("ft"),
            "fgm": totals.get("fgm"),
            "fga": totals.get("fga"),
            "fg3m": totals.get("fg3m"),
            "fg3a": totals.get("fg3a"),
            "ftm": totals.get("ftm"),
            "fta": totals.get("fta"),
        }

    status_block = ((competitions[0] if competitions else {}) or {}).get("status") or {}
    type_info = status_block.get("type") or {}
    state = str(type_info.get("state") or "").lower()
    if state == "in":
        status = "live"
    elif state == "post" or type_info.get("completed") is True:
        status = "final"
    else:
        status = "scheduled"

    result = {
        "provider": "espn",
        "cache_ttl_seconds": LIVE_BOX_TTL_SECONDS,
        "polled_at": datetime.now(timezone.utc).isoformat(),
        "espn_event_id": eid,
        "status": status,
        "status_detail": type_info.get("shortDetail") or type_info.get("detail"),
        "home": home,
        "away": away,
    }
    CACHE.set(cache_key, result, LIVE_BOX_TTL_SECONDS)
    return result
