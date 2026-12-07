"""Shared ESPN public API helpers + abbreviation normalization."""

from __future__ import annotations

import os
from typing import Optional

import requests

from scripts.team_utils import find_team_profile

ESPN_USER_AGENT = os.environ.get(
    "ESPN_USER_AGENT",
    "Mozilla/5.0 (compatible; CourtOracle/1.0; +https://github.com/nba-predict)",
)
ESPN_TIMEOUT_SECONDS = float(os.environ.get("ESPN_TIMEOUT_SECONDS", "10"))

# ESPN scoreboard/standings abbreviations → our nba_teams.json abbreviations
ESPN_ABBR_ALIASES = {
    "GS": "GSW",
    "NO": "NOP",
    "NY": "NYK",
    "SA": "SAS",
    "UTAH": "UTA",
    "WSH": "WAS",
    "PHO": "PHX",
    "BK": "BKN",
}


def normalize_team_abbr(abbr: Optional[str]) -> Optional[str]:
    if not abbr:
        return None
    key = str(abbr).strip().upper()
    key = ESPN_ABBR_ALIASES.get(key, key)
    profile = find_team_profile(abbreviation=key)
    if profile:
        return str(profile.get("abbreviation") or key).upper()
    return key


def resolve_team(abbr: Optional[str] = None, team_name: Optional[str] = None):
    normalized = normalize_team_abbr(abbr)
    if normalized:
        profile = find_team_profile(abbreviation=normalized)
        if profile:
            return profile
    if team_name:
        return find_team_profile(team_name=team_name)
    return None


def espn_get(url: str, params: Optional[dict] = None) -> dict:
    resp = requests.get(
        url,
        params=params or {},
        timeout=ESPN_TIMEOUT_SECONDS,
        headers={"User-Agent": ESPN_USER_AGENT, "Accept": "application/json"},
    )
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict):
        raise ValueError("Unexpected ESPN payload type")
    return payload
