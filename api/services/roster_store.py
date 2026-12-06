"""ESPN roster tables in the prediction-log Postgres database (Neon).

Connection handling is shared with prediction_store: pooled DATABASE_URL for app traffic,
DATABASE_URL_UNPOOLED (when set) for DDL, DEV_DATABASE_URL from .env.local for laptops, and the
ALLOW_PRODUCTION_DATABASE guard. All SQL uses %s placeholders and no session state, so it is safe
behind Neon's PgBouncer (transaction mode).

Writers: scripts/sync_espn_rosters.py (monthly). Readers: the API's roster selection, through
load_active_roster(), which caches for ROSTER_CACHE_SECONDS and returns None when no database is
configured or the tables are empty, so callers fall back to data/raw/players_raw.csv.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional, Sequence

import pandas as pd

from api.services import prediction_store

PLAYERS_TABLE = "roster_players"
TEAM_STATE_TABLE = "roster_team_state"
CHANGES_TABLE = "roster_changes"

ROSTER_STALE_DAYS = float(os.environ.get("ROSTER_STALE_DAYS", "45"))
ROSTER_CACHE_SECONDS = float(os.environ.get("ROSTER_CACHE_SECONDS", "600"))

SCHEMA_STATEMENTS: List[str] = [
    f"""CREATE TABLE IF NOT EXISTS {PLAYERS_TABLE} (
    espn_athlete_id BIGINT PRIMARY KEY,
    nba_person_id BIGINT,
    team_id BIGINT,
    team_abbr TEXT,
    espn_team_id INTEGER,
    full_name TEXT NOT NULL,
    position TEXT,
    jersey TEXT,
    status TEXT,
    injury_status TEXT,
    on_roster BOOLEAN NOT NULL DEFAULT TRUE,
    source_hash TEXT NOT NULL,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
)""",
    f"CREATE INDEX IF NOT EXISTS {PLAYERS_TABLE}_team_idx ON {PLAYERS_TABLE} (team_id) WHERE on_roster",
    f"CREATE INDEX IF NOT EXISTS {PLAYERS_TABLE}_nba_person_idx ON {PLAYERS_TABLE} (nba_person_id)",
    f"""CREATE TABLE IF NOT EXISTS {TEAM_STATE_TABLE} (
    team_id BIGINT PRIMARY KEY,
    espn_team_id INTEGER NOT NULL,
    team_abbr TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    athlete_count INTEGER NOT NULL,
    checked_at TIMESTAMPTZ NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL
)""",
    f"""CREATE TABLE IF NOT EXISTS {CHANGES_TABLE} (
    id BIGSERIAL PRIMARY KEY,
    run_id TEXT NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    espn_athlete_id BIGINT NOT NULL,
    change TEXT NOT NULL,
    from_team_id BIGINT,
    to_team_id BIGINT,
    detail TEXT
)""",
    f"CREATE INDEX IF NOT EXISTS {CHANGES_TABLE}_changed_at_idx ON {CHANGES_TABLE} (changed_at)",
    f"CREATE INDEX IF NOT EXISTS {CHANGES_TABLE}_athlete_idx ON {CHANGES_TABLE} (espn_athlete_id)",
]

PLAYER_FIELDS = (
    "espn_athlete_id", "nba_person_id", "team_id", "team_abbr", "espn_team_id", "full_name",
    "position", "jersey", "status", "injury_status", "on_roster",
)

# execute(sql, params, fetch) -> list of row tuples (empty list when fetch is False)
Executor = Callable[[str, Sequence, bool], List[tuple]]


def source_hash(row: dict) -> str:
    """Stable hash of the stored attributes; an upsert with the same hash is a no-op."""
    payload = [row.get(key) for key in PLAYER_FIELDS[1:]]
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def _psycopg_execute(ddl: bool = False) -> Executor:
    runner = prediction_store._run_ddl if ddl else prediction_store._run

    def execute(sql: str, params: Sequence = (), fetch: bool = False) -> List[tuple]:
        def fn(cur):
            cur.execute(sql, tuple(params))
            return cur.fetchall() if fetch else []

        return runner(fn)

    return execute


class RosterStore:
    """Thin SQL layer. `execute` is injectable so tests (and non-psycopg transports) can swap it."""

    def __init__(self, execute: Optional[Executor] = None, ddl_execute: Optional[Executor] = None):
        self.execute = execute or _psycopg_execute()
        self.ddl_execute = ddl_execute or (execute if execute is not None else _psycopg_execute(ddl=True))

    def ensure_schema(self) -> None:
        for statement in SCHEMA_STATEMENTS:
            self.ddl_execute(statement, (), False)

    def team_states(self) -> Dict[int, dict]:
        rows = self.execute(
            f"SELECT team_id, espn_team_id, team_abbr, fingerprint, athlete_count, checked_at, changed_at "
            f"FROM {TEAM_STATE_TABLE}",
            (), True,
        )
        keys = ("team_id", "espn_team_id", "team_abbr", "fingerprint", "athlete_count", "checked_at", "changed_at")
        return {int(r[0]): dict(zip(keys, r)) for r in rows}

    def players_by_ids(self, espn_ids: Iterable[int]) -> Dict[int, dict]:
        ids = sorted({int(i) for i in espn_ids})
        if not ids:
            return {}
        cols = PLAYER_FIELDS + ("source_hash",)
        rows = self.execute(
            f"SELECT {', '.join(cols)} FROM {PLAYERS_TABLE} WHERE espn_athlete_id = ANY(%s)",
            (ids,), True,
        )
        return {int(r[0]): dict(zip(cols, r)) for r in rows}

    def roster_ids(self, team_id: int) -> set:
        rows = self.execute(
            f"SELECT espn_athlete_id FROM {PLAYERS_TABLE} WHERE team_id = %s AND on_roster",
            (int(team_id),), True,
        )
        return {int(r[0]) for r in rows}

    def upsert_player(self, row: dict) -> bool:
        """Insert or update one player. Returns True when a row was written (something changed)."""
        values = {key: row.get(key) for key in PLAYER_FIELDS}
        values["source_hash"] = source_hash(values)
        cols = list(values)
        # nba_person_id is excluded: an unresolved name must not erase a known mapping.
        compared = [c for c in cols if c not in ("espn_athlete_id", "nba_person_id")]
        updates = ", ".join(
            f"{c} = EXCLUDED.{c}" if c != "nba_person_id"
            else f"nba_person_id = COALESCE(EXCLUDED.nba_person_id, {PLAYERS_TABLE}.nba_person_id)"
            for c in cols if c != "espn_athlete_id"
        )
        rows = self.execute(
            f"INSERT INTO {PLAYERS_TABLE} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
            f"ON CONFLICT (espn_athlete_id) DO UPDATE SET {updates}, updated_at = now() "
            # Compare the real columns (not just the stored hash) so a row edited out of band still heals.
            f"WHERE ({', '.join(f'{PLAYERS_TABLE}.{c}' for c in compared)}) "
            f"IS DISTINCT FROM ({', '.join(f'EXCLUDED.{c}' for c in compared)}) "
            f"RETURNING espn_athlete_id",
            [values[c] for c in cols], True,
        )
        return bool(rows)

    def detach_players(self, espn_ids: Iterable[int], team_id: int) -> int:
        """Mark players off `team_id` (waived, released, or not on any roster this run)."""
        ids = sorted({int(i) for i in espn_ids})
        if not ids:
            return 0
        rows = self.execute(
            f"UPDATE {PLAYERS_TABLE} SET on_roster = FALSE, team_id = NULL, team_abbr = NULL, espn_team_id = NULL, "
            f"source_hash = 'detached', updated_at = now() "
            f"WHERE espn_athlete_id = ANY(%s) AND team_id = %s RETURNING espn_athlete_id",
            (ids, int(team_id)), True,
        )
        return len(rows)

    def save_team_state(self, team_id: int, espn_team_id: int, team_abbr: str, fingerprint: str,
                        athlete_count: int, checked_at: datetime, changed: bool) -> None:
        self.execute(
            f"INSERT INTO {TEAM_STATE_TABLE} (team_id, espn_team_id, team_abbr, fingerprint, athlete_count, checked_at, changed_at) "
            f"VALUES (%s, %s, %s, %s, %s, %s, %s) "
            f"ON CONFLICT (team_id) DO UPDATE SET espn_team_id = EXCLUDED.espn_team_id, team_abbr = EXCLUDED.team_abbr, "
            f"fingerprint = EXCLUDED.fingerprint, athlete_count = EXCLUDED.athlete_count, checked_at = EXCLUDED.checked_at"
            + (", changed_at = EXCLUDED.changed_at" if changed else ""),
            (int(team_id), int(espn_team_id), team_abbr, fingerprint, int(athlete_count), checked_at, checked_at),
            False,
        )

    def touch_checked(self, team_ids: Iterable[int], checked_at: datetime) -> None:
        ids = sorted({int(i) for i in team_ids})
        if ids:
            self.execute(
                f"UPDATE {TEAM_STATE_TABLE} SET checked_at = %s WHERE team_id = ANY(%s)",
                (checked_at, ids), False,
            )

    def unmapped_players(self) -> List[dict]:
        rows = self.execute(
            f"SELECT espn_athlete_id, full_name, team_id FROM {PLAYERS_TABLE} "
            f"WHERE on_roster AND nba_person_id IS NULL",
            (), True,
        )
        return [{"espn_athlete_id": int(r[0]), "full_name": r[1], "team_id": r[2]} for r in rows]

    def set_nba_person_id(self, espn_athlete_id: int, nba_person_id: int) -> None:
        """Mapping only; source_hash is left alone so the next detail upsert still compares cleanly."""
        self.execute(
            f"UPDATE {PLAYERS_TABLE} SET nba_person_id = %s, updated_at = now() "
            f"WHERE espn_athlete_id = %s AND nba_person_id IS NULL",
            (int(nba_person_id), int(espn_athlete_id)), False,
        )

    def log_changes(self, run_id: str, changes: List[dict]) -> None:
        for change in changes:
            self.execute(
                f"INSERT INTO {CHANGES_TABLE} (run_id, espn_athlete_id, change, from_team_id, to_team_id, detail) "
                f"VALUES (%s, %s, %s, %s, %s, %s)",
                (run_id, int(change["espn_athlete_id"]), change["change"], change.get("from_team_id"),
                 change.get("to_team_id"), change.get("detail")),
                False,
            )

    def active_roster_rows(self) -> List[dict]:
        cols = ("espn_athlete_id", "nba_person_id", "team_id", "team_abbr", "full_name", "position", "jersey",
                "status", "injury_status", "updated_at")
        rows = self.execute(
            f"SELECT p.{', p.'.join(cols)}, s.checked_at FROM {PLAYERS_TABLE} p "
            f"JOIN {TEAM_STATE_TABLE} s ON s.team_id = p.team_id WHERE p.on_roster",
            (), True,
        )
        return [dict(zip(cols + ("checked_at",), r)) for r in rows]


# ---- app read path ---------------------------------------------------------------------------

_cache_lock = threading.Lock()
_cache: Dict[str, object] = {"at": 0.0, "dsn": None, "value": None}


def configured() -> bool:
    return prediction_store.backend() == "postgres"


def _as_utc(value) -> Optional[datetime]:
    if value is None:
        return None
    ts = pd.Timestamp(value)
    if pd.isna(ts):
        return None
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts.tz_convert("UTC").to_pydatetime()


def roster_frame_from_rows(rows: List[dict]) -> Optional[dict]:
    """Shape DB rows like players_raw.csv (PLAYER_ID = NBA person id when mapped)."""
    if not rows:
        return None
    df = pd.DataFrame(rows)
    frame = pd.DataFrame({
        "PLAYER_ID": pd.to_numeric(df["nba_person_id"], errors="coerce"),
        "PLAYER_NAME": df["full_name"].astype(str),
        "TEAM_ID": pd.to_numeric(df["team_id"], errors="coerce"),
        "TEAM_ABBREVIATION": df["team_abbr"],
        "ROSTER_STATUS": 1,
        "ESPN_ATHLETE_ID": pd.to_numeric(df["espn_athlete_id"], errors="coerce"),
        "POSITION": df["position"],
        "JERSEY": df["jersey"],
    })
    checked = {}
    for team_id, value in zip(frame["TEAM_ID"], df["checked_at"]):
        if pd.notna(team_id):
            checked[int(team_id)] = _as_utc(value)
    return {"frame": frame, "checked_at_by_team": checked}


def load_active_roster(force: bool = False) -> Optional[dict]:
    """{'frame': DataFrame, 'checked_at_by_team': {team_id: datetime}} or None (use the CSV)."""
    if not configured():
        return None
    dsn = prediction_store.database_url()
    now = time.monotonic()
    with _cache_lock:
        if not force and _cache["dsn"] == dsn and now - float(_cache["at"]) < ROSTER_CACHE_SECONDS:
            return _cache["value"]  # type: ignore[return-value]
    try:
        value = roster_frame_from_rows(RosterStore().active_roster_rows())
    except Exception as exc:  # tables missing (never synced) or DB down: fall back to the CSV
        print(f"Warning: roster_store read failed, using players_raw.csv: {exc}", flush=True)
        value = None
    with _cache_lock:
        _cache.update({"at": now, "dsn": dsn, "value": value})
    return value


def clear_cache() -> None:
    with _cache_lock:
        _cache.update({"at": 0.0, "dsn": None, "value": None})


def freshness(checked_at: Iterable[Optional[datetime]], now: Optional[datetime] = None) -> dict:
    """Roster age for a response: oldest check among the given teams."""
    now = now or datetime.now(timezone.utc)
    stamps = [ts for ts in checked_at if ts is not None]
    if not stamps:
        return {"roster_as_of_utc": None, "roster_age_days": None, "roster_is_stale": True}
    oldest = min(stamps)
    age_days = (now - oldest).total_seconds() / 86400.0
    return {
        "roster_as_of_utc": oldest.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "roster_age_days": round(age_days, 1),
        "roster_is_stale": age_days > ROSTER_STALE_DAYS,
    }
