"""Every NBA team must survive ingest and appear wherever all 30 teams are listed.

Regression for the missing Pelicans: the ESPN schedule fallback looked teams up by
ESPN's own abbreviations, so games involving NO, SA, GS, NY, UTAH or WSH were dropped.
"""

import json
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.services.espn_common import ESPN_ABBR_ALIASES, normalize_team_abbr, resolve_team
from scripts import fetch_schedule
from scripts.team_utils import find_team_profile, load_nba_teams

# Canonical abbreviations as ESPN writes them on the scoreboard / standings.
ESPN_CODES = {
    "ATL": "ATL", "BOS": "BOS", "BKN": "BKN", "CHA": "CHA", "CHI": "CHI", "CLE": "CLE",
    "DAL": "DAL", "DEN": "DEN", "DET": "DET", "GSW": "GS", "HOU": "HOU", "IND": "IND",
    "LAC": "LAC", "LAL": "LAL", "MEM": "MEM", "MIA": "MIA", "MIL": "MIL", "MIN": "MIN",
    "NOP": "NO", "NYK": "NY", "OKC": "OKC", "ORL": "ORL", "PHI": "PHI", "PHX": "PHX",
    "POR": "POR", "SAC": "SAC", "SAS": "SA", "TOR": "TOR", "UTA": "UTAH", "WAS": "WSH",
}


def _teams():
    return load_nba_teams()


def test_config_lists_30_teams():
    teams = _teams()
    assert len(teams) == 30
    assert {t["abbreviation"] for t in teams} == set(ESPN_CODES)


@pytest.mark.parametrize("canonical", sorted(ESPN_CODES))
def test_ingest_mapping_resolves_every_team_from_espn_code(canonical):
    profile = find_team_profile(abbreviation=canonical)
    espn_code = ESPN_CODES[canonical]
    assert normalize_team_abbr(espn_code) == canonical
    resolved = resolve_team(abbr=espn_code)
    assert resolved is not None and int(resolved["team_id"]) == int(profile["team_id"])
    # Name fallback also lands on the same team.
    by_name = resolve_team(abbr="???", team_name=profile["name"])
    assert by_name is not None and int(by_name["team_id"]) == int(profile["team_id"])


def test_alias_map_only_points_at_real_teams():
    canonical = {t["abbreviation"] for t in _teams()}
    for espn_code, target in ESPN_ABBR_ALIASES.items():
        assert target in canonical, espn_code


def _event(event_id, away_code, home_code, away_name, home_name, when):
    return {
        "id": event_id,
        "date": when,
        "competitions": [{
            "competitors": [
                {"homeAway": "home", "team": {"abbreviation": home_code, "displayName": home_name}},
                {"homeAway": "away", "team": {"abbreviation": away_code, "displayName": away_name}},
            ]
        }],
    }


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_espn_schedule_fallback_keeps_games_for_all_30_teams(monkeypatch):
    teams = sorted(_teams(), key=lambda t: t["abbreviation"])
    start = datetime.now(timezone.utc).replace(hour=23, minute=0, second=0, microsecond=0)
    events_by_day = {}
    # Pair teams so every team plays once, using ESPN codes on both sides.
    for i in range(15):
        away, home = teams[i], teams[29 - i]
        day = start + timedelta(days=i % 3)
        key = day.strftime("%Y%m%d")
        events_by_day.setdefault(key, []).append(_event(
            f"40191{i:04d}",
            ESPN_CODES[away["abbreviation"]],
            ESPN_CODES[home["abbreviation"]],
            away["name"],
            home["name"],
            day.strftime("%Y-%m-%dT%H:%MZ"),
        ))
    # Also cover the alias teams against each other, e.g. NO @ SA, GS @ UTAH, NY @ WSH.
    alias_pairs = [("NOP", "SAS"), ("GSW", "UTA"), ("NYK", "WAS")]
    by_abbr = {t["abbreviation"]: t for t in teams}
    for j, (a, h) in enumerate(alias_pairs):
        key = start.strftime("%Y%m%d")
        events_by_day.setdefault(key, []).append(_event(
            f"40192{j:04d}", ESPN_CODES[a], ESPN_CODES[h], by_abbr[a]["name"], by_abbr[h]["name"],
            start.strftime("%Y-%m-%dT%H:%MZ"),
        ))

    def fake_get(url, params=None, timeout=None, headers=None):
        return _Resp({"events": events_by_day.get((params or {}).get("dates"), [])})

    monkeypatch.setattr(fetch_schedule.requests, "get", fake_get)
    df = fetch_schedule._fallback_from_espn(days_ahead=3)

    assert len(df) == 18, df
    seen = set(df["HOME_TEAM_ID"].astype(int)) | set(df["AWAY_TEAM_ID"].astype(int))
    missing = sorted(t["abbreviation"] for t in teams if int(t["team_id"]) not in seen)
    assert missing == []
    abbrs = set(df["HOME_TEAM_ABBR"]) | set(df["AWAY_TEAM_ABBR"])
    assert abbrs == set(ESPN_CODES), "schedule must store canonical abbreviations"
    nop = df[(df["HOME_TEAM_ABBR"] == "NOP") | (df["AWAY_TEAM_ABBR"] == "NOP")]
    assert len(nop) == 2


def _espn_standings_payload():
    entries = []
    for t in _teams():
        entries.append({
            "team": {
                "abbreviation": ESPN_CODES[t["abbreviation"]],
                "displayName": t["name"],
                "name": t["name"].split()[-1],
            },
            "stats": [
                {"name": "wins", "value": 10},
                {"name": "losses", "value": 10},
                {"name": "winPercent", "value": 0.5},
            ],
        })
    east = [e for e, t in zip(entries, _teams())]
    return {
        "children": [
            {"name": "Eastern Conference", "standings": {"entries": east[:15]}},
            {"name": "Western Conference", "standings": {"entries": east[15:]}},
        ]
    }


def test_standings_include_all_30_teams(api, monkeypatch):
    from api.services import standings

    payload = _espn_standings_payload()
    monkeypatch.setattr(standings, "espn_get", lambda *a, **k: payload)
    if hasattr(standings, "_CACHE"):
        try:
            standings._CACHE.clear()
        except Exception:
            pass
    client = TestClient(api.app)
    resp = client.get("/standings")
    assert resp.status_code == 200, resp.text
    rows = resp.json()["teams"]
    abbrs = {r["abbrev"] for r in rows}
    assert len(rows) == 30
    assert abbrs == set(ESPN_CODES)
    assert "NOP" in abbrs
    assert sum(1 for r in rows if r["conference"] == "West") == 15
    assert sum(1 for r in rows if r["conference"] == "East") == 15


def test_frontend_team_map_lists_all_30_teams():
    from pathlib import Path
    src = Path("frontend/src/teams.ts").read_text()
    for abbr in ESPN_CODES:
        assert f"{abbr}:" in src or f"'{abbr}'" in src or f'"{abbr}"' in src, abbr
