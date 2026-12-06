"""ESPN roster sync: cheap fingerprint check, per-player fetches, moves/drops, idempotency, app reads."""
from collections import Counter
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
import requests

from api.services import roster_store
from scripts import sync_espn_rosters as sync

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
TOR, MEM, DAL = 28, 29, 6  # ESPN team ids


def _athlete(aid, team=None, jersey="1", pos="G", name=None, injury=None):
    payload = {"id": str(aid), "fullName": name or f"Player {aid}", "jersey": jersey,
               "position": {"abbreviation": pos}, "status": {"type": "active"},
               "injuries": [{"status": injury}] if injury else []}
    if team:
        payload["team"] = {"$ref": f"http://x/seasons/2027/teams/{team}?lang=en"}
    return payload


class FakeClient:
    season = 2027

    def __init__(self, rosters):
        self.rosters = {t: dict(players) for t, players in rosters.items()}
        self.calls = Counter()
        self.fail_listing = set()

    def team_athlete_ids(self, espn_team_id):
        self.calls["listing"] += 1
        if espn_team_id in self.fail_listing:
            raise RuntimeError("boom")
        return sorted(self.rosters.get(espn_team_id, {}))

    def team_roster(self, espn_team_id):
        self.calls["team_roster"] += 1
        return [_athlete(aid, **attrs) for aid, attrs in self.rosters[espn_team_id].items()]

    def athlete(self, aid):
        self.calls["athlete"] += 1
        for team, players in self.rosters.items():
            if aid in players:
                return _athlete(aid, team=team, **players[aid])
        raise RuntimeError("unknown athlete")


class MemoryStore:
    """Same interface as RosterStore, in memory."""

    def __init__(self):
        self.players = {}
        self.states = {}
        self.changes = []
        self.writes = 0

    def ensure_schema(self):
        pass

    def team_states(self):
        return {k: dict(v) for k, v in self.states.items()}

    def players_by_ids(self, ids):
        return {i: dict(self.players[i]) for i in ids if i in self.players}

    def roster_ids(self, team_id):
        return {i for i, p in self.players.items() if p["team_id"] == team_id and p["on_roster"]}

    def upsert_player(self, row):
        values = {k: row.get(k) for k in roster_store.PLAYER_FIELDS}
        prior = self.players.get(values["espn_athlete_id"])
        if prior and prior.get("nba_person_id") is not None and values["nba_person_id"] is None:
            values["nba_person_id"] = prior["nba_person_id"]
        if prior and {k: prior.get(k) for k in values} == values:
            return False
        self.players[values["espn_athlete_id"]] = values
        self.writes += 1
        return True

    def detach_players(self, ids, team_id):
        n = 0
        for i in ids:
            p = self.players.get(i)
            if p and p["team_id"] == team_id:
                p.update(on_roster=False, team_id=None, team_abbr=None, espn_team_id=None)
                n += 1
                self.writes += 1
        return n

    def save_team_state(self, team_id, espn_team_id, team_abbr, fp, count, checked_at, changed):
        prior = self.states.get(team_id, {})
        self.states[team_id] = {"team_id": team_id, "fingerprint": fp, "athlete_count": count,
                                "checked_at": checked_at,
                                "changed_at": checked_at if changed or not prior else prior["changed_at"]}

    def touch_checked(self, team_ids, checked_at):
        for t in team_ids:
            self.states[t]["checked_at"] = checked_at

    def unmapped_players(self):
        return [{"espn_athlete_id": i, "full_name": p["full_name"], "team_id": p["team_id"]}
                for i, p in self.players.items() if p["on_roster"] and p["nba_person_id"] is None]

    def set_nba_person_id(self, aid, nba_id):
        self.players[aid]["nba_person_id"] = nba_id

    def log_changes(self, run_id, changes):
        self.changes.extend(changes)


def _rosters(n=10):
    return {
        TOR: {100 + i: {"jersey": str(i)} for i in range(n)},
        MEM: {200 + i: {"jersey": str(i)} for i in range(n)},
        DAL: {300 + i: {"jersey": str(i)} for i in range(n)},
    }


def _run(client, store, **kw):
    return sync.RosterSync(client, store, lambda name, team: None, now=lambda: NOW, log=lambda m: None, **kw).run(
        [TOR, MEM, DAL])


@pytest.fixture()
def seeded():
    client, store = FakeClient(_rosters()), MemoryStore()
    first = _run(client, store)
    client.calls.clear()
    store.writes = 0
    return client, store, first


def test_fingerprint_is_order_independent_and_set_based():
    assert sync.fingerprint([3, 1, 2]) == sync.fingerprint([1, 2, 3, 3])
    assert sync.fingerprint([1, 2]) != sync.fingerprint([1, 2, 4])


def test_first_run_seeds_each_team_with_one_roster_call(seeded):
    _client, store, first = seeded
    assert first.teams_seeded == 3 and first.players_added == 30
    assert first.calls == {"listing": 3, "team_roster": 3}
    assert len(store.players) == 30 and len(store.states) == 3


def test_rerun_with_no_changes_only_lists(seeded):
    client, store, _ = seeded
    second = _run(client, store)
    assert second.teams_unchanged == 3 and second.teams_changed == 0
    assert dict(client.calls) == {"listing": 3}
    assert store.writes == 0 and second.players_added == second.players_removed == 0


def test_signing_fetches_only_that_player(seeded):
    client, store, _ = seeded
    client.rosters[TOR][999] = {"jersey": "55", "name": "New Guy"}
    result = _run(client, store)
    assert result.teams_changed == 1 and result.players_added == 1
    assert dict(client.calls) == {"listing": 3, "athlete": 1}
    assert store.players[999]["team_abbr"] == "TOR" and store.players[999]["jersey"] == "55"
    assert store.writes == 1
    assert store.changes[-1]["change"] == "added"


def test_trade_moves_player_without_dropping_him(seeded):
    client, store, _ = seeded
    client.rosters[DAL][205] = client.rosters[MEM].pop(205)  # MEM -> DAL
    result = _run(client, store)
    assert result.players_moved == 1 and result.players_removed == 0 and result.players_added == 0
    assert dict(client.calls) == {"listing": 3, "athlete": 1}
    assert store.players[205]["team_abbr"] == "DAL" and store.players[205]["on_roster"]
    move = [c for c in store.changes if c["change"] == "moved"][-1]
    assert move["from_team_id"] == 1610612763 and move["to_team_id"] == 1610612742


def test_trade_is_a_move_regardless_of_processing_order(seeded):
    client, store, _ = seeded
    client.rosters[MEM][101] = client.rosters[TOR].pop(101)  # TOR (28) -> MEM (29): drop side listed first
    result = _run(client, store)
    assert result.players_moved == 1 and result.players_removed == 0
    assert store.players[101]["team_abbr"] == "MEM"


def test_release_marks_player_off_roster_with_no_fetch(seeded):
    client, store, _ = seeded
    client.rosters[TOR].pop(103)
    result = _run(client, store)
    assert result.players_removed == 1
    assert dict(client.calls) == {"listing": 3}
    assert store.players[103]["on_roster"] is False and store.players[103]["team_id"] is None


def test_short_or_failed_listing_never_drops_players(seeded):
    client, store, _ = seeded
    client.rosters[TOR] = {100: {"jersey": "0"}}  # ESPN glitch: 1 athlete
    client.fail_listing.add(MEM)
    result = _run(client, store)
    assert sorted(result.teams_failed) == ["MEM", "TOR"]
    assert len(store.roster_ids(1610612761)) == 10 and len(store.roster_ids(1610612763)) == 10


def test_failed_player_fetch_leaves_fingerprint_for_retry(seeded):
    client, store, _ = seeded
    client.rosters[TOR][999] = {"jersey": "55"}
    real = client.athlete
    client.athlete = lambda aid: (_ for _ in ()).throw(RuntimeError("timeout"))
    result = _run(client, store)
    assert result.teams_failed == ["TOR"]
    client.athlete = real
    retry = _run(client, store)
    assert retry.players_added == 1 and 999 in store.players


def test_dry_run_writes_nothing():
    client, store = FakeClient(_rosters()), MemoryStore()
    result = _run(client, store, dry_run=True)
    assert result.players_added == 30 and store.players == {} and store.states == {}


def test_refresh_details_updates_changed_attributes_only(seeded):
    client, store, _ = seeded
    client.rosters[TOR][104]["jersey"] = "99"
    result = _run(client, store, refresh_details=True)
    assert result.players_updated == 1
    assert store.players[104]["jersey"] == "99"


def test_unmapped_players_get_nba_ids_without_espn_calls(seeded):
    client, store, _ = seeded
    s = sync.RosterSync(client, store, lambda name, team: 42 if name == "Player 100" else None,
                        now=lambda: NOW, log=lambda m: None)
    result = s.run([TOR, MEM, DAL])
    assert result.players_mapped == 1 and store.players[100]["nba_person_id"] == 42
    assert dict(client.calls) == {"listing": 3}


def test_parse_athlete_core_and_site_shapes():
    core = sync.parse_athlete(_athlete(7, team=TOR, jersey="12", pos="F", injury="Out"))
    assert core == {"espn_athlete_id": 7, "full_name": "Player 7", "position": "F", "jersey": "12",
                    "status": "active", "injury_status": "Out", "espn_team_id": TOR}
    assert sync.parse_athlete(_athlete(8), espn_team_id=MEM)["espn_team_id"] == MEM


def test_espn_team_map_covers_all_30_teams():
    import json

    teams = {t["team_id"]: t["abbreviation"] for t in json.load(open("config/nba_teams.json"))}
    assert len(sync.ESPN_TEAMS) == 30
    for nba_id, abbr in sync.ESPN_TEAMS.values():
        assert teams[nba_id] == abbr


def test_client_retries_server_errors_then_gives_up_on_404(monkeypatch):
    class Resp:
        def __init__(self, code, body=None):
            self.status_code, self._body = code, body

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

        def json(self):
            return self._body

    class Session:
        def __init__(self, replies):
            self.replies, self.headers = list(replies), {}

        def get(self, url, params=None, timeout=None):
            assert timeout
            return self.replies.pop(0)

    sleeps = []
    ok = Session([Resp(503), Resp(429), Resp(200, {"items": [{"$ref": "http://x/athletes/5?lang=en"}]})])
    client = sync.EspnRosterClient(season=2027, session=ok, sleep=sleeps.append)
    assert client.team_athlete_ids(28) == [5]
    assert client.calls["listing"] == 3 and len(sleeps) >= 2

    missing = sync.EspnRosterClient(season=2027, session=Session([Resp(404)]), sleep=sleeps.append)
    with pytest.raises(RuntimeError):
        missing.athlete(1)
    assert missing.calls["athlete"] == 1


def test_current_season_rolls_over_in_july():
    assert sync.current_season(datetime(2026, 12, 6, tzinfo=timezone.utc)) == 2027
    assert sync.current_season(datetime(2027, 3, 1, tzinfo=timezone.utc)) == 2027
    assert sync.current_season(datetime(2027, 7, 15, tzinfo=timezone.utc)) == 2028


# ---- store SQL shape (no database) ----------------------------------------------------------

def test_store_upsert_sql_is_conditional_and_keeps_known_mapping():
    seen = []

    def execute(sql, params=(), fetch=False):
        seen.append((sql, list(params)))
        return []

    store = roster_store.RosterStore(execute=execute)
    assert store.upsert_player({"espn_athlete_id": 1, "full_name": "A", "team_id": 5, "on_roster": True}) is False
    sql = seen[-1][0]
    assert "ON CONFLICT (espn_athlete_id) DO UPDATE" in sql and "IS DISTINCT FROM" in sql
    assert "COALESCE(EXCLUDED.nba_person_id, roster_players.nba_person_id)" in sql
    store.ensure_schema()
    assert all("IF NOT EXISTS" in stmt for stmt, _ in seen[1:])


# ---- app read path --------------------------------------------------------------------------

def _db_roster(checked_at):
    rows = [
        {"espn_athlete_id": 1, "nba_person_id": 1630173, "team_id": 1610612761, "team_abbr": "TOR",
         "full_name": "Precious Achiuwa", "position": "F", "jersey": "5", "status": "active",
         "injury_status": None, "updated_at": checked_at, "checked_at": checked_at},
        {"espn_athlete_id": 2, "nba_person_id": None, "team_id": 1610612761, "team_abbr": "TOR",
         "full_name": "Rookie Guy", "position": "G", "jersey": "0", "status": "active",
         "injury_status": None, "updated_at": checked_at, "checked_at": checked_at},
    ]
    return roster_store.roster_frame_from_rows(rows)


def test_freshness_flags_rosters_older_than_45_days():
    fresh = roster_store.freshness([NOW - timedelta(days=3)], now=NOW)
    stale = roster_store.freshness([NOW - timedelta(days=50), NOW - timedelta(days=2)], now=NOW)
    assert fresh["roster_is_stale"] is False and fresh["roster_as_of_utc"] == "2026-12-03T15:00:00Z"
    assert stale["roster_is_stale"] is True and stale["roster_age_days"] == 50.0
    assert roster_store.freshness([None], now=NOW)["roster_is_stale"] is True


def test_projection_reads_database_roster_when_configured(api, monkeypatch):
    monkeypatch.setattr(roster_store, "load_active_roster", lambda force=False: _db_roster(NOW))
    projection = api._player_projection_for_team(
        1610612761, pd.Series({"pts_last10": 112.0, "reb_last10": 44.0, "ast_last10": 25.0}))
    names = {p["player_name"] for p in projection["players"]}
    assert names == {"Precious Achiuwa", "Rookie Guy"}


def test_projection_falls_back_to_csv_without_database(api):
    assert roster_store.load_active_roster() is None  # conftest clears DATABASE_URL
    frame, source = api._roster_players_frame()
    assert source == "csv" and not frame.empty
    info = api._roster_freshness([1610612761, 1610612763])
    assert info["roster_source"] == "csv_snapshot" and info["roster_status"] == "stale"


def test_predict_response_stamps_roster_as_of(api, monkeypatch):
    from fastapi.testclient import TestClient

    checked = datetime.now(timezone.utc) - timedelta(days=2)
    monkeypatch.setattr(roster_store, "load_active_roster", lambda force=False: _db_roster(checked))
    game = api._load_upcoming_games_df().sort_values("GAME_DATE").iloc[0]
    with TestClient(api.app) as client:
        body = client.post("/predict/team", json={
            "home_team_id": int(game["HOME_TEAM_ID"]), "away_team_id": int(game["AWAY_TEAM_ID"]),
            "game_id": str(game["GAME_ID"]), "model": "champion",
            "include_player_projection": False, "include_headlines": False,
        }).json()
    # Only TOR has rows in the fake roster, so a game without TOR has no check time -> stale.
    assert body["roster"]["roster_source"] == "database"
    assert body["roster_status"] in ("fresh", "stale")
    assert "roster_as_of_utc" in body


def test_injury_joins_on_current_roster_team(api, monkeypatch):
    """A traded player's injury row still carries his old team; it must follow him to the new one."""
    monkeypatch.setattr(roster_store, "load_active_roster", lambda force=False: _db_roster(NOW))
    injuries = pd.DataFrame([{
        "PLAYER_ID": 1630173, "PLAYER_NAME": "Precious Achiuwa", "TEAM_ID": 1610612758,  # old team SAC
        "GAME_DATE": "2026-12-06", "INJURY_STATUS": "Out", "INJURY_SEVERITY": 1.0,
        "INJURY_RETURN_DATE": None, "IS_UNAVAILABLE": True,
    }])
    monkeypatch.setattr(api, "_load_injuries_projection_frame", lambda: injuries)
    projection = api._player_projection_for_team(
        1610612761, pd.Series({"pts_last10": 112.0, "reb_last10": 44.0, "ast_last10": 25.0}))
    achiuwa = next(p for p in projection["players"] if p["player_name"] == "Precious Achiuwa")
    assert achiuwa["injury_status"] == "Out"
