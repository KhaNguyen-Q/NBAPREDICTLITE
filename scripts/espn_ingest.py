"""Fill games_raw.csv and player_game_logs_raw.csv from ESPN box scores.

Used by get_data when stats.nba.com is unreachable (GitHub Actions IPs are blocked). For each day after
the latest GAME_DATE already in the CSVs, completed games come from ESPN `scoreboard?dates=` and their box
scores from `summary?event=`, converted to the exact nba_api column layout. Rows already in the CSVs win
over ESPN rows, and a later nba_api fetch rewrites both files wholesale.

Also the fast pipeline profile's results step (get_data.ingest_recent_results) and the season backfill:

    python scripts/espn_ingest.py --start 2026-10-01 --end 2026-12-05

Re-running is safe. A game whose team rows (and, for regular-season games, player logs) are already stored
is skipped from the scoreboard alone, without its summary request; the CSVs are written after every
--chunk-days chunk, so an interrupted run keeps what it fetched and the next run continues.

Two id spaces. GAME_ID is the NBA id (8 digits once read as a number, e.g. 22601201) when
upcoming_games.csv or the prediction log has the same teams within a day of the ESPN date, else the bare
numeric ESPN event id (9 digits, starting 4, e.g. 401909853; the same id fetch_schedule's ESPN fallback
writes). The two ranges cannot collide. ESPN publishes no NBA game id and stats.nba.com / cdn.nba.com are
blocked from CI, so most backfilled games keep the ESPN id. That is fine because GAME_ID is only a join key:
it pairs a game's two team rows and joins a game to the prediction log. Features order games by
(TEAM_ID, GAME_DATE), never by GAME_ID, and GAME_ID / SEASON_ID are never model inputs (the API
neutralizes them at serve time). Ids stay numeric because every reader round-trips GAME_ID through
read_csv, and one non-numeric value would turn the whole column into zero-padded strings that no longer
join with the prediction log.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
import os
import re
import sys
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from api.services.espn_common import espn_get, resolve_team
from api.services.live_boxscore import _players_from_side

RAW_DIR = "data/raw"
ESPN_SCOREBOARD_URL = os.environ.get(
    "ESPN_SCOREBOARD_URL",
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
)
ESPN_SUMMARY_URL = os.environ.get(
    "ESPN_SUMMARY_URL",
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary",
)
# A whole season plus the offseason gap fits, so a refresh after months without ingest is not cut short.
ESPN_INGEST_MAX_DAYS = int(os.environ.get("ESPN_INGEST_MAX_DAYS", "400"))
# Results are written to the CSVs after every chunk, so an interrupted backfill resumes where it stopped.
ESPN_INGEST_CHUNK_DAYS = int(os.environ.get("ESPN_INGEST_CHUNK_DAYS", "7"))
ESPN_INGEST_SLEEP_SECONDS = float(os.environ.get("ESPN_INGEST_SLEEP_SECONDS", "0.3"))
ESPN_INGEST_RETRIES = int(os.environ.get("ESPN_INGEST_RETRIES", "2"))

GAMES_COLUMNS = [
    "SEASON_ID", "TEAM_ID", "TEAM_ABBREVIATION", "TEAM_NAME", "GAME_ID", "GAME_DATE", "MATCHUP", "WL",
    "MIN", "PTS", "FGM", "FGA", "FG_PCT", "FG3M", "FG3A", "FG3_PCT", "FTM", "FTA", "FT_PCT",
    "OREB", "DREB", "REB", "AST", "STL", "BLK", "TOV", "PF", "PLUS_MINUS",
]
PLAYER_LOG_COLUMNS = [
    "SEASON_ID", "PLAYER_ID", "Game_ID", "GAME_DATE", "MATCHUP", "WL", "MIN",
    "FGM", "FGA", "FG_PCT", "FG3M", "FG3A", "FG3_PCT", "FTM", "FTA", "FT_PCT",
    "OREB", "DREB", "REB", "AST", "STL", "BLK", "TOV", "PF", "PTS", "PLUS_MINUS",
    "VIDEO_AVAILABLE", "TEAM_ID",
]
# ESPN season.type -> NBA SEASON_ID / GAME_ID prefix (1 preseason, 2 regular, 4 playoffs, 5 play-in).
SEASON_TYPE_PREFIX = {1: "1", 2: "2", 3: "4", 5: "5"}
# player_game_logs_raw.csv only holds regular season games (playergamelog season_type_all_star).
PLAYER_LOG_SEASON_TYPES = {2}
NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def normalize_person_name(name) -> str:
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text.replace("'", "").replace("\u2019", ""))
    tokens = [tok for tok in text.split() if tok not in NAME_SUFFIXES]
    return " ".join(tokens)


def _int_or_none(value) -> Optional[int]:
    try:
        if value is None or pd.isna(value):
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


class PlayerIdResolver:
    """Map ESPN athlete names to NBA PLAYER_IDs: name + team, then a unique name, then nba_api's bundled list."""

    def __init__(self, players_df: Optional[pd.DataFrame] = None, use_static: bool = True):
        self.by_name_team: Dict[Tuple[str, int], int] = {}
        self.by_name: Dict[str, set] = {}
        if players_df is not None and not players_df.empty and "PLAYER_ID" in players_df.columns:
            name_cols = [c for c in players_df.columns if str(c).startswith("PLAYER_NAME")]
            for _, row in players_df.iterrows():
                pid = _int_or_none(row.get("PLAYER_ID"))
                if pid is None:
                    continue
                team_id = _int_or_none(row.get("TEAM_ID"))
                for col in name_cols:
                    raw = str(row.get(col) or "")
                    if "," in raw:
                        last, first = raw.split(",", 1)
                        raw = f"{first} {last}"
                    key = normalize_person_name(raw)
                    if not key:
                        continue
                    self.by_name.setdefault(key, set()).add(pid)
                    if team_id is not None:
                        self.by_name_team[(key, team_id)] = pid
        self.static_by_name: Dict[str, List[Tuple[int, bool]]] = {}
        if use_static:
            try:
                from nba_api.stats.static import players as static_players

                for item in static_players.get_players():
                    key = normalize_person_name(item.get("full_name"))
                    if key:
                        self.static_by_name.setdefault(key, []).append((int(item["id"]), bool(item.get("is_active"))))
            except Exception as exc:
                print(f"Warning: nba_api static player list unavailable: {exc}")

    def resolve(self, name, team_id) -> Tuple[Optional[int], Optional[str]]:
        key = normalize_person_name(name)
        if not key:
            return None, None
        if team_id is not None and (key, int(team_id)) in self.by_name_team:
            return self.by_name_team[(key, int(team_id))], "name_team"
        ids = self.by_name.get(key) or set()
        if len(ids) == 1:
            return next(iter(ids)), "name"
        if ids:
            return None, None
        candidates = self.static_by_name.get(key) or []
        active = [pid for pid, is_active in candidates if is_active]
        if len(active) == 1:
            return active[0], "static_active"
        if len(candidates) == 1:
            return candidates[0][0], "static"
        return None, None


def _read_csv(path, **kwargs) -> pd.DataFrame:
    if not path or not os.path.exists(path):
        return pd.DataFrame()
    try:
        return pd.read_csv(path, **kwargs)
    except Exception:
        return pd.DataFrame()


def latest_game_date(path) -> Optional[date]:
    df = _read_csv(path, usecols=lambda c: c == "GAME_DATE")
    if df.empty:
        return None
    dates = pd.to_datetime(df["GAME_DATE"], errors="coerce").dropna()
    return dates.max().date() if not dates.empty else None


def _load_prediction_log(prediction_log_path) -> pd.DataFrame:
    from api.services import prediction_store

    if prediction_store.backend() == "postgres":
        df = prediction_store.load_prediction_log_df(
            columns=["game_id", "game_date", "home_team_id", "away_team_id"]
        )
        return df.astype({"game_id": str}) if "game_id" in df.columns else df
    return _read_csv(prediction_log_path, dtype={"game_id": str})


def load_game_id_index(upcoming_path=None, prediction_log_path=None) -> List[dict]:
    """Known (date, home, away) -> game id pairs from the schedule and the prediction log."""
    index = []
    sources = [
        (_read_csv(upcoming_path, dtype={"GAME_ID": str}), "GAME_ID", "GAME_DATE", "HOME_TEAM_ID", "AWAY_TEAM_ID"),
        (_load_prediction_log(prediction_log_path), "game_id", "game_date", "home_team_id", "away_team_id"),
    ]
    for df, id_col, date_col, home_col, away_col in sources:
        if df.empty or not {id_col, date_col, home_col, away_col}.issubset(df.columns):
            continue
        work = df[[id_col, date_col, home_col, away_col]].copy()
        work[date_col] = pd.to_datetime(work[date_col], errors="coerce", utc=True).dt.tz_convert(None)
        work[home_col] = pd.to_numeric(work[home_col], errors="coerce")
        work[away_col] = pd.to_numeric(work[away_col], errors="coerce")
        work[id_col] = work[id_col].astype(str).str.strip()
        work = work.dropna(subset=[date_col, home_col, away_col])
        work = work[work[id_col].str.fullmatch(r"\d+")]
        # The prediction log stores NBA ids after an int round-trip (22600329 for 0022600329).
        work[id_col] = work[id_col].where(work[id_col].str.len() != 8, work[id_col].str.zfill(10))
        for row in work.drop_duplicates().itertuples(index=False):
            index.append({
                "game_id": row[0],
                "game_date": row[1].date(),
                "home_team_id": int(row[2]),
                "away_team_id": int(row[3]),
            })
    return index


def match_game_id(index: List[dict], game_date: date, home_id: int, away_id: int, espn_id: str) -> Tuple[str, bool]:
    # ESPN-fallback schedules store the event id (with a UTC date), so allow a one-day skew.
    for row in index:
        if row["game_id"] == espn_id:
            return espn_id, True
    for row in index:
        if (
            row["home_team_id"] == home_id
            and row["away_team_id"] == away_id
            and abs((row["game_date"] - game_date).days) <= 1
        ):
            return row["game_id"], True
    return espn_id, False


def _get_with_retry(url, params) -> dict:
    last_exc = None
    for attempt in range(ESPN_INGEST_RETRIES + 1):
        try:
            return espn_get(url, params=params)
        except Exception as exc:
            last_exc = exc
            time.sleep(1.0 + attempt)
    raise last_exc


def _pct(made, attempted) -> float:
    return round(made / attempted, 3) if attempted else 0.0


def _shooting_columns(stats: dict) -> dict:
    fgm, fga = int(stats.get("fgm") or 0), int(stats.get("fga") or 0)
    fg3m, fg3a = int(stats.get("fg3m") or 0), int(stats.get("fg3a") or 0)
    ftm, fta = int(stats.get("ftm") or 0), int(stats.get("fta") or 0)
    return {
        "FGM": fgm, "FGA": fga, "FG_PCT": _pct(fgm, fga),
        "FG3M": fg3m, "FG3A": fg3a, "FG3_PCT": _pct(fg3m, fg3a),
        "FTM": ftm, "FTA": fta, "FT_PCT": _pct(ftm, fta),
    }


def _count(stats: dict, key: str) -> int:
    value = stats.get(key)
    return int(value) if isinstance(value, (int, float)) else 0


def _season_start_year(event: dict, game_date: date) -> int:
    season_year = _int_or_none((event.get("season") or {}).get("year"))
    if season_year:
        return season_year - 1
    return game_date.year if game_date.month >= 9 else game_date.year - 1


def parse_game(event: dict, summary: dict, game_date: date, id_index: List[dict], resolver: PlayerIdResolver):
    """Return (team_rows, player_rows, unmatched_names, matched_nba_id) for one completed game."""
    competition = (event.get("competitions") or [{}])[0] or {}
    sides = {}
    for comp in competition.get("competitors") or []:
        side = str(comp.get("homeAway") or "").lower()
        team = comp.get("team") or {}
        profile = resolve_team(abbr=team.get("abbreviation"), team_name=team.get("displayName"))
        if side not in {"home", "away"} or not profile or profile.get("team_id") is None:
            return [], [], [], False
        sides[side] = {
            "team_id": int(profile["team_id"]),
            "abbr": str(profile.get("abbreviation")).upper(),
            "name": profile.get("name") or team.get("displayName"),
            "score": _int_or_none(comp.get("score")),
        }
    if set(sides) != {"home", "away"} or sides["home"]["score"] is None or sides["away"]["score"] is None:
        return [], [], [], False

    season_type = _int_or_none((event.get("season") or {}).get("type")) or 2
    prefix = SEASON_TYPE_PREFIX.get(season_type)
    if prefix is None:
        return [], [], [], False
    season_id = int(f"{prefix}{_season_start_year(event, game_date)}")
    espn_id = str(event.get("id"))
    game_id, matched = match_game_id(
        id_index, game_date, sides["home"]["team_id"], sides["away"]["team_id"], espn_id
    )
    # nba_api sums rounded player minutes (often 239/241); regulation plus overtime is close enough.
    period = _int_or_none((competition.get("status") or event.get("status") or {}).get("period")) or 4
    team_minutes = 240 + 25 * max(0, period - 4)

    box = summary.get("boxscore") or {}
    by_team_id = {info["team_id"]: (side, info) for side, info in sides.items()}
    team_rows, player_rows, unmatched = [], [], []
    for entry in box.get("players") or []:
        players, totals, team_meta = _players_from_side(entry)
        if team_meta.get("team_id") not in by_team_id:
            continue
        side, info = by_team_id[team_meta["team_id"]]
        opp = sides["away" if side == "home" else "home"]
        matchup = f"{info['abbr']} vs. {opp['abbr']}" if side == "home" else f"{info['abbr']} @ {opp['abbr']}"
        diff = info["score"] - opp["score"]
        wl = "W" if diff > 0 else "L"
        team_rows.append({
            "SEASON_ID": season_id,
            "TEAM_ID": info["team_id"],
            "TEAM_ABBREVIATION": info["abbr"],
            "TEAM_NAME": info["name"],
            "GAME_ID": game_id,
            "GAME_DATE": game_date.isoformat(),
            "MATCHUP": matchup,
            "WL": wl,
            "MIN": team_minutes,
            "PTS": info["score"],
            **_shooting_columns(totals),
            "OREB": _count(totals, "oreb"),
            "DREB": _count(totals, "dreb"),
            "REB": _count(totals, "rebounds"),
            "AST": _count(totals, "assists"),
            "STL": _count(totals, "steals"),
            "BLK": _count(totals, "blocks"),
            "TOV": _count(totals, "turnovers"),
            "PF": _count(totals, "fouls"),
            "PLUS_MINUS": float(diff),
        })
        if season_type not in PLAYER_LOG_SEASON_TYPES:
            continue
        for player in players:
            if player.get("did_not_play") or not isinstance(player.get("minutes"), (int, float)):
                continue
            player_id, _ = resolver.resolve(player.get("player_name"), info["team_id"])
            if player_id is None:
                unmatched.append(f"{player.get('player_name')} ({info['abbr']})")
                continue
            player_rows.append({
                "SEASON_ID": season_id,
                "PLAYER_ID": player_id,
                "Game_ID": game_id,
                "GAME_DATE": game_date.isoformat(),
                "MATCHUP": matchup,
                "WL": wl,
                "MIN": int(player["minutes"]),
                **_shooting_columns(player),
                "OREB": _count(player, "oreb"),
                "DREB": _count(player, "dreb"),
                "REB": _count(player, "rebounds"),
                "AST": _count(player, "assists"),
                "STL": _count(player, "steals"),
                "BLK": _count(player, "blocks"),
                "TOV": _count(player, "turnovers"),
                "PF": _count(player, "fouls"),
                "PTS": _count(player, "points"),
                "PLUS_MINUS": _count(player, "plus_minus"),
                "VIDEO_AVAILABLE": 0,
                "TEAM_ID": info["team_id"],
            })
    if len(team_rows) != 2:
        return [], [], [], False
    return team_rows, player_rows, unmatched, matched


def _daterange(start: date, end: date) -> Iterable[date]:
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def _event_team_ids(event: dict) -> Optional[Tuple[int, int, int]]:
    """(home_team_id, away_team_id, season_type) from a scoreboard event, without the summary call."""
    competition = (event.get("competitions") or [{}])[0] or {}
    ids = {}
    for comp in competition.get("competitors") or []:
        team = comp.get("team") or {}
        profile = resolve_team(abbr=team.get("abbreviation"), team_name=team.get("displayName"))
        if not profile or profile.get("team_id") is None:
            return None
        ids[str(comp.get("homeAway") or "").lower()] = int(profile["team_id"])
    if set(ids) != {"home", "away"}:
        return None
    season_type = _int_or_none((event.get("season") or {}).get("type")) or 2
    return ids["home"], ids["away"], season_type


def existing_team_days(path: str) -> set:
    """{(TEAM_ID, 'YYYY-MM-DD')} already stored in games_raw.csv or player_game_logs_raw.csv."""
    df = _read_csv(path, usecols=lambda c: c in ("TEAM_ID", "GAME_DATE"))
    if df.empty or not {"TEAM_ID", "GAME_DATE"}.issubset(df.columns):
        return set()
    team = pd.to_numeric(df["TEAM_ID"], errors="coerce")
    day = pd.to_datetime(df["GAME_DATE"], errors="coerce").dt.strftime("%Y-%m-%d")
    ok = team.notna() & day.notna()
    return set(zip(team[ok].astype(int), day[ok]))


def already_stored(teams: Tuple[int, int, int], day: date, games_have: set, logs_have: set) -> bool:
    """True when both team rows (and, for regular-season games, player logs) are already in the CSVs."""
    home, away, season_type = teams
    key = day.isoformat()
    if (home, key) not in games_have or (away, key) not in games_have:
        return False
    if season_type in PLAYER_LOG_SEASON_TYPES:
        return (home, key) in logs_have and (away, key) in logs_have
    return True


def fetch_espn_rows(
    start: date,
    end: date,
    id_index: List[dict],
    resolver: PlayerIdResolver,
    games_have: Optional[set] = None,
    logs_have: Optional[set] = None,
) -> dict:
    """Completed games from start..end. Games already in the CSVs are skipped before their summary call."""
    games_have = games_have or set()
    logs_have = logs_have or set()
    team_rows, player_rows, unmatched = [], [], []
    stats = {
        "days_scanned": 0, "days_failed": 0, "games_completed": 0, "games_parsed": 0,
        "games_skipped": 0, "games_already_stored": 0, "games_nba_id_matched": 0, "summary_failures": 0,
        "requests": 0,
    }
    for day in _daterange(start, end):
        stats["days_scanned"] += 1
        if ESPN_INGEST_SLEEP_SECONDS > 0 and stats["requests"]:
            time.sleep(ESPN_INGEST_SLEEP_SECONDS)
        stats["requests"] += 1
        try:
            scoreboard = _get_with_retry(ESPN_SCOREBOARD_URL, {"dates": day.strftime("%Y%m%d")})
        except Exception as exc:
            print(f"Warning: ESPN scoreboard failed for {day}: {exc}")
            stats["days_failed"] += 1
            continue
        events = [
            ev for ev in scoreboard.get("events") or []
            if ((ev.get("status") or {}).get("type") or {}).get("completed") is True
        ]
        for event in events:
            stats["games_completed"] += 1
            teams = _event_team_ids(event)
            if teams is not None and already_stored(teams, day, games_have, logs_have):
                stats["games_already_stored"] += 1
                continue
            if ESPN_INGEST_SLEEP_SECONDS > 0:
                time.sleep(ESPN_INGEST_SLEEP_SECONDS)
            stats["requests"] += 1
            try:
                summary = _get_with_retry(ESPN_SUMMARY_URL, {"event": event.get("id")})
            except Exception as exc:
                print(f"Warning: ESPN summary failed for event {event.get('id')} on {day}: {exc}")
                stats["summary_failures"] += 1
                continue
            teams, players, missing, matched = parse_game(event, summary, day, id_index, resolver)
            if not teams:
                stats["games_skipped"] += 1
                continue
            stats["games_parsed"] += 1
            stats["games_nba_id_matched"] += int(matched)
            team_rows.extend(teams)
            player_rows.extend(players)
            unmatched.extend(missing)
    if stats["days_scanned"] and stats["days_failed"] == stats["days_scanned"]:
        raise RuntimeError(f"ESPN scoreboard failed for every day from {start} to {end}")
    return {
        "games": pd.DataFrame(team_rows, columns=GAMES_COLUMNS),
        "player_logs": pd.DataFrame(player_rows, columns=PLAYER_LOG_COLUMNS),
        "unmatched_players": unmatched,
        "stats": stats,
    }


def merge_into_csv(path: str, new_rows: pd.DataFrame, keys: List[str], columns: List[str]) -> int:
    """Append rows whose keys are not already in the CSV; existing rows always win. Returns rows added."""
    if new_rows.empty:
        return 0
    new_rows = new_rows.drop_duplicates(subset=keys, keep="first")
    id_cols = {c: str for c in ("GAME_ID", "Game_ID")}
    existing = _read_csv(path, dtype=id_cols)
    if existing.empty or not set(columns).issubset(existing.columns):
        if not existing.empty:
            print(f"Warning: {path} columns do not match the nba_api schema; rewriting with ESPN rows merged in.")
        merged = pd.concat([existing, new_rows], ignore_index=True) if not existing.empty else new_rows
        merged = merged.reindex(columns=columns)
        before = len(existing)
        merged["_KEY_DATE"] = pd.to_datetime(merged["GAME_DATE"], errors="coerce").dt.strftime("%Y-%m-%d")
        merged = merged.drop_duplicates(subset=[k if k != "GAME_DATE" else "_KEY_DATE" for k in keys], keep="first")
        merged = merged.drop(columns=["_KEY_DATE"])
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        merged.to_csv(path, index=False)
        return len(merged) - before

    def key_frame(df):
        out = pd.DataFrame(index=df.index)
        for key in keys:
            if key == "GAME_DATE":
                out[key] = pd.to_datetime(df[key], errors="coerce").dt.strftime("%Y-%m-%d")
            else:
                out[key] = pd.to_numeric(df[key], errors="coerce")
        return out

    existing_keys = set(map(tuple, key_frame(existing).itertuples(index=False)))
    new_keys = key_frame(new_rows)
    keep = [tuple(row) not in existing_keys for row in new_keys.itertuples(index=False)]
    to_add = new_rows[keep].reindex(columns=list(existing.columns))
    if to_add.empty:
        return 0
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        needs_newline = False
        if fh.tell() > 0:
            fh.seek(-1, os.SEEK_END)
            needs_newline = fh.read(1) not in (b"\n", b"\r")
    with open(path, "a", encoding="utf-8", newline="") as fh:
        if needs_newline:
            fh.write("\n")
        to_add.to_csv(fh, index=False, header=False, lineterminator="\n")
    return len(to_add)


def update_player_teams(players_path: str, player_logs: pd.DataFrame) -> int:
    """Point matched players at the team they last played for on ESPN (trades, free agency)."""
    if player_logs.empty or not os.path.exists(players_path):
        return 0
    # players_raw.csv has two PLAYER_NAME columns; keep the original header instead of pandas' PLAYER_NAME.1.
    with open(players_path, encoding="utf-8", newline="") as fh:
        header = next(csv.reader(fh), [])
    players = _read_csv(players_path)
    if len(header) != len(players.columns):
        return 0
    if players.empty or not {"PLAYER_ID", "TEAM_ID"}.issubset(players.columns):
        return 0
    latest = (
        player_logs.assign(_DATE=pd.to_datetime(player_logs["GAME_DATE"], errors="coerce"))
        .sort_values("_DATE")
        .drop_duplicates(subset=["PLAYER_ID"], keep="last")
        .set_index("PLAYER_ID")["TEAM_ID"]
        .astype(int)
    )
    pids = pd.to_numeric(players["PLAYER_ID"], errors="coerce")
    new_team = pids.map(latest)
    current = pd.to_numeric(players["TEAM_ID"], errors="coerce")
    changed = new_team.notna() & (new_team != current)
    if not changed.any():
        return 0
    players.loc[changed, "TEAM_ID"] = new_team[changed].astype(int)
    if "TEAM_ABBREVIATION" in players.columns:
        from scripts.team_utils import find_team_profile

        players.loc[changed, "TEAM_ABBREVIATION"] = new_team[changed].map(
            lambda tid: (find_team_profile(team_id=int(tid)) or {}).get("abbreviation")
        )
    players.to_csv(players_path, index=False, header=header)
    return int(changed.sum())


def ingest(
    raw_dir: str = RAW_DIR,
    start: Optional[date] = None,
    end: Optional[date] = None,
    max_days: int = ESPN_INGEST_MAX_DAYS,
    prediction_log_path: Optional[str] = os.path.join("reports", "prediction_log.csv"),
    update_players: bool = True,
    chunk_days: Optional[int] = None,
    time_budget_seconds: Optional[float] = None,
) -> dict:
    """Fetch completed ESPN games in [start, end] into games_raw.csv and player_game_logs_raw.csv.

    Idempotent and resumable: games whose rows are already stored are skipped before their summary
    call, and the CSVs are written after every `chunk_days` chunk. With `time_budget_seconds` the run
    stops between chunks once the budget is spent (summary["complete"] is False); the next run starts
    from the latest stored date and continues.
    """
    games_path = os.path.join(raw_dir, "games_raw.csv")
    logs_path = os.path.join(raw_dir, "player_game_logs_raw.csv")
    players_path = os.path.join(raw_dir, "players_raw.csv")
    today = datetime.now(timezone.utc).date()
    end = end or today

    # Re-scan the latest stored day so games still in progress during the previous run get picked up.
    latest_games = latest_game_date(games_path)
    latest_logs = latest_game_date(logs_path)
    if start is None:
        known = [d for d in (latest_games, latest_logs) if d is not None]
        start = min(known) if known else end - timedelta(days=max_days)
    floor = end - timedelta(days=max_days)
    capped = start < floor
    start = max(start, floor)
    print(f"ESPN ingest: scanning {start} .. {end}" + (f" (capped at {max_days} days)" if capped else ""))

    resolver = PlayerIdResolver(_read_csv(players_path))
    id_index = load_game_id_index(os.path.join(raw_dir, "upcoming_games.csv"), prediction_log_path)
    games_have = existing_team_days(games_path)
    logs_have = existing_team_days(logs_path)

    fetched = {"stats": Counter(), "unmatched_players": [], "player_logs_seen": 0}
    games_added = logs_added = teams_updated = 0
    chunk_days = max(1, int(chunk_days or ESPN_INGEST_CHUNK_DAYS))
    chunk_start = start
    days_failed_all = True
    started = time.monotonic()
    stopped_early_at = None
    while chunk_start <= end:
        if time_budget_seconds and time.monotonic() - started > time_budget_seconds:
            stopped_early_at = chunk_start
            print(f"ESPN ingest: time budget of {time_budget_seconds:.0f}s spent; stopping before {chunk_start}")
            break
        chunk_end = min(end, chunk_start + timedelta(days=chunk_days - 1))
        try:
            part = fetch_espn_rows(chunk_start, chunk_end, id_index, resolver, games_have, logs_have)
            days_failed_all = False
        except RuntimeError as exc:  # every scoreboard in the chunk failed
            print(f"Warning: {exc}")
            part = None
        if part is not None:
            games, logs = part["games"], part["player_logs"]
            # Written per chunk so an interrupted backfill keeps what it already fetched.
            games_added += merge_into_csv(games_path, games, ["TEAM_ID", "GAME_DATE"], GAMES_COLUMNS)
            logs_added += merge_into_csv(logs_path, logs, ["PLAYER_ID", "GAME_DATE"], PLAYER_LOG_COLUMNS)
            if update_players:
                teams_updated += update_player_teams(players_path, logs)
            for frame, have in ((games, games_have), (logs, logs_have)):
                if not frame.empty:
                    have.update(zip(frame["TEAM_ID"].astype(int), frame["GAME_DATE"].astype(str)))
            fetched["stats"].update(part["stats"])
            fetched["unmatched_players"].extend(part["unmatched_players"])
            fetched["player_logs_seen"] += len(logs)
            print(
                f"ESPN ingest {chunk_start}..{chunk_end}: {part['stats']['games_parsed']} games parsed, "
                f"{part['stats']['games_already_stored']} already stored, {len(games)} team rows, {len(logs)} player rows"
            )
        chunk_start = chunk_end + timedelta(days=1)
    if days_failed_all and stopped_early_at is None:
        raise RuntimeError(f"ESPN scoreboard failed for every day from {start} to {end}")
    fetched["stats"] = dict(fetched["stats"])

    unmatched = fetched["unmatched_players"]
    max_game_date = latest_game_date(games_path)
    player_rows_seen = fetched["player_logs_seen"] + len(unmatched)
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "window_capped": capped,
        "complete": stopped_early_at is None,
        "resume_from": stopped_early_at.isoformat() if stopped_early_at else None,
        **fetched["stats"],
        "game_rows_fetched": int(games_added),
        "game_rows_added": int(games_added),
        "player_rows_fetched": int(fetched["player_logs_seen"]),
        "player_rows_added": int(logs_added),
        "players_unmatched": len(unmatched),
        "player_match_rate": round(fetched["player_logs_seen"] / player_rows_seen, 4) if player_rows_seen else None,
        "unmatched_sample": sorted(set(unmatched))[:25],
        "player_teams_updated": teams_updated,
        "max_game_date": max_game_date.isoformat() if max_game_date else None,
    }
    print(
        f"ESPN ingest: {summary['games_parsed']} games parsed ({summary['games_nba_id_matched']} with NBA ids), "
        f"{games_added} team rows and {logs_added} player rows added, "
        f"{len(unmatched)} player rows skipped (unmatched), {summary['games_skipped']} games skipped"
    )
    return summary


def _parse_date(text):
    return datetime.strptime(text, "%Y-%m-%d").date() if text else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw-dir", default=RAW_DIR)
    parser.add_argument("--start", help="YYYY-MM-DD (default: latest GAME_DATE in the CSVs)")
    parser.add_argument("--end", help="YYYY-MM-DD (default: today UTC)")
    parser.add_argument("--max-days", type=int, default=ESPN_INGEST_MAX_DAYS)
    parser.add_argument("--prediction-log", default=os.path.join("reports", "prediction_log.csv"))
    parser.add_argument("--no-update-players", action="store_true")
    parser.add_argument("--chunk-days", type=int, default=ESPN_INGEST_CHUNK_DAYS,
                        help="days fetched between CSV writes (an interrupted run resumes from the CSVs)")
    args = parser.parse_args(argv)
    summary = ingest(
        raw_dir=args.raw_dir,
        start=_parse_date(args.start),
        end=_parse_date(args.end),
        max_days=args.max_days,
        prediction_log_path=args.prediction_log,
        update_players=not args.no_update_players,
        chunk_days=args.chunk_days,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
