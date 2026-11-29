"""NBA standings via ESPN public API (free, no key)."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from api.services.espn_common import espn_get, normalize_team_abbr, resolve_team
from api.services.ttl_cache import CACHE

STANDINGS_PROVIDER = os.environ.get("STANDINGS_PROVIDER", "espn").strip().lower()
STANDINGS_TTL_SECONDS = float(os.environ.get("STANDINGS_TTL_SECONDS", "600"))  # 10 min default
ESPN_STANDINGS_URL = os.environ.get(
    "ESPN_STANDINGS_URL",
    "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings",
)


def _stat_map(stats: List[dict]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for item in stats or []:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        out[name] = item
    return out


def _stat_number(stat_item: Optional[dict], default: float = 0.0) -> float:
    if not isinstance(stat_item, dict):
        return float(default)
    value = stat_item.get("value")
    if value is None:
        display = stat_item.get("displayValue")
        try:
            return float(str(display).replace("%", "").strip())
        except Exception:
            return float(default)
    try:
        return float(value)
    except Exception:
        return float(default)


def _parse_entries(entries: List[dict], conference: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for entry in entries or []:
        team = entry.get("team") or {}
        raw_abbr = team.get("abbreviation")
        abbr = normalize_team_abbr(raw_abbr) or str(raw_abbr or "").upper()
        profile = resolve_team(abbr=abbr, team_name=team.get("displayName") or team.get("name"))
        if profile:
            abbr = str(profile.get("abbreviation") or abbr).upper()
            team_id = int(profile["team_id"])
            name = str(profile.get("name") or team.get("displayName") or abbr)
        else:
            team_id = None
            name = str(team.get("displayName") or team.get("name") or abbr)

        stats = _stat_map(entry.get("stats") or [])
        wins = int(round(_stat_number(stats.get("wins"))))
        losses = int(round(_stat_number(stats.get("losses"))))
        pct = _stat_number(stats.get("winPercent"))
        if pct == 0.0 and (wins + losses) > 0:
            pct = wins / float(wins + losses)
        gb = _stat_number(stats.get("gamesBehind"))

        logo_url = None
        logos = team.get("logos") or []
        if isinstance(logos, list) and logos:
            href = (logos[0] or {}).get("href")
            if href:
                logo_url = str(href)

        rows.append({
            "abbrev": abbr,
            "name": name,
            "w": wins,
            "l": losses,
            "pct": round(float(pct), 4),
            "gb": round(float(gb), 1),
            "conference": conference,
            "team_id": team_id,
            "logo_url": logo_url,
            "seed": int(round(_stat_number(stats.get("playoffSeed")))) if "playoffSeed" in stats else None,
        })
    return rows


def _fetch_espn_standings() -> List[Dict[str, Any]]:
    payload = espn_get(ESPN_STANDINGS_URL)
    rows: List[Dict[str, Any]] = []
    for child in payload.get("children") or []:
        name = str(child.get("name") or child.get("abbreviation") or "").lower()
        if "east" in name:
            conference = "East"
        elif "west" in name:
            conference = "West"
        else:
            conference = "All"
        standings = child.get("standings") or {}
        rows.extend(_parse_entries(standings.get("entries") or [], conference=conference))
    return rows


def get_standings(conference: str = "all") -> Dict[str, Any]:
    """Return standings payload for east|west|all."""
    conf = (conference or "all").strip().lower()
    if conf not in {"east", "west", "all"}:
        raise ValueError("conference must be east, west, or all")

    if STANDINGS_PROVIDER not in {"espn", "espn_public"}:
        raise RuntimeError(f"Unsupported STANDINGS_PROVIDER={STANDINGS_PROVIDER}")

    cache_key = "standings:espn:all"
    teams = CACHE.get(cache_key)
    if teams is None:
        teams = _fetch_espn_standings()
        CACHE.set(cache_key, teams, STANDINGS_TTL_SECONDS)

    if conf == "east":
        filtered = [t for t in teams if str(t.get("conference")).lower() == "east"]
    elif conf == "west":
        filtered = [t for t in teams if str(t.get("conference")).lower() == "west"]
    else:
        filtered = list(teams)

    filtered = sorted(
        filtered,
        key=lambda t: (-float(t.get("pct") or 0.0), -int(t.get("w") or 0), int(t.get("l") or 0)),
    )
    return {
        "conference": conf,
        "provider": "espn",
        "cache_ttl_seconds": STANDINGS_TTL_SECONDS,
        "teams": filtered,
        "count": len(filtered),
    }
