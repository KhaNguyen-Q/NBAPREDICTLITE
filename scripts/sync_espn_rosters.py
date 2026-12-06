"""Monthly ESPN roster sync into Postgres (roster_players / roster_team_state / roster_changes).

Cheap check first, then fetch only what changed:

1. For each of the 30 teams, GET the ESPN core `teams/{id}/athletes` listing (~2 KB, athlete ids only).
2. Fingerprint = sha256 of the sorted athlete ids. Same as the stored fingerprint: skip the team.
3. Changed team: diff the ids against roster_players.
   - added ids: fetch just that athlete (`athletes/{id}`, ~5 KB) and upsert. A player already stored on
     another team is recorded as a move.
   - removed ids that did not show up on another team this run: marked off the roster.
   A team with no stored state yet (first run) is seeded with one `teams/{id}/roster` call instead of
   one call per player.
4. The team's fingerprint is saved only after its players are written, so a failed run is retried by
   the next run. Re-running is safe: unchanged teams cost one small request each and write nothing.

Usage:
    python scripts/sync_espn_rosters.py              # normal run (uses DATABASE_URL / DEV_DATABASE_URL)
    python scripts/sync_espn_rosters.py --dry-run    # fetch + diff, write nothing
    python scripts/sync_espn_rosters.py --refresh-details   # also refetch every rostered player's detail
    python scripts/sync_espn_rosters.py --teams TOR,MEM
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional

import requests

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from api.services.espn_common import ESPN_USER_AGENT  # noqa: E402

CORE_BASE = os.environ.get("ESPN_CORE_BASE", "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba")
SITE_BASE = os.environ.get("ESPN_SITE_BASE", "https://site.api.espn.com/apis/site/v2/sports/basketball/nba")
SLEEP_SECONDS = float(os.environ.get("ESPN_ROSTER_SLEEP_SECONDS", "0.25"))
TIMEOUT_SECONDS = float(os.environ.get("ESPN_ROSTER_TIMEOUT_SECONDS", "10"))
RETRIES = int(os.environ.get("ESPN_ROSTER_RETRIES", "3"))
# A listing this short is treated as an ESPN glitch, not a real roster, so nobody gets dropped.
MIN_ROSTER_SIZE = int(os.environ.get("ESPN_ROSTER_MIN_SIZE", "8"))

# ESPN team id -> NBA team id / our abbreviation (ESPN ids are stable; verified against /teams Dec 2026).
ESPN_TEAMS: Dict[int, tuple] = {
    1: (1610612737, "ATL"), 2: (1610612738, "BOS"), 3: (1610612740, "NOP"), 4: (1610612741, "CHI"),
    5: (1610612739, "CLE"), 6: (1610612742, "DAL"), 7: (1610612743, "DEN"), 8: (1610612765, "DET"),
    9: (1610612744, "GSW"), 10: (1610612745, "HOU"), 11: (1610612754, "IND"), 12: (1610612746, "LAC"),
    13: (1610612747, "LAL"), 14: (1610612748, "MIA"), 15: (1610612749, "MIL"), 16: (1610612750, "MIN"),
    17: (1610612751, "BKN"), 18: (1610612752, "NYK"), 19: (1610612753, "ORL"), 20: (1610612755, "PHI"),
    21: (1610612756, "PHX"), 22: (1610612757, "POR"), 23: (1610612758, "SAC"), 24: (1610612759, "SAS"),
    25: (1610612760, "OKC"), 26: (1610612762, "UTA"), 27: (1610612764, "WAS"), 28: (1610612761, "TOR"),
    29: (1610612763, "MEM"), 30: (1610612766, "CHA"),
}
NBA_TO_ESPN = {nba_id: espn_id for espn_id, (nba_id, _abbr) in ESPN_TEAMS.items()}


def current_season(now: Optional[datetime] = None) -> int:
    """ESPN labels a season by the year it ends (2026-27 -> 2027)."""
    override = os.environ.get("ESPN_ROSTER_SEASON")
    if override:
        return int(override)
    now = now or datetime.now(timezone.utc)
    return now.year + 1 if now.month >= 7 else now.year


def fingerprint(athlete_ids: Iterable[int]) -> str:
    joined = ",".join(str(i) for i in sorted({int(a) for a in athlete_ids}))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:24]


def _ref_id(ref: Optional[str], kind: str) -> Optional[int]:
    match = re.search(rf"/{kind}/(\d+)", ref or "")
    return int(match.group(1)) if match else None


def _injury_status(injuries) -> Optional[str]:
    for item in injuries or []:
        if isinstance(item, dict) and item.get("status"):
            return str(item["status"])
    return None


def parse_athlete(payload: dict, espn_team_id: Optional[int] = None) -> dict:
    """Normalize a core `athletes/{id}` payload or one entry of the site `roster` list."""
    position = payload.get("position") or {}
    status = payload.get("status") or {}
    team = payload.get("team") or {}
    team_from_ref = _ref_id(team.get("$ref") if isinstance(team, dict) else None, "teams")
    return {
        "espn_athlete_id": int(payload["id"]),
        "full_name": str(payload.get("fullName") or payload.get("displayName") or "").strip(),
        "position": position.get("abbreviation") if isinstance(position, dict) else None,
        "jersey": str(payload["jersey"]) if payload.get("jersey") not in (None, "") else None,
        "status": (status.get("type") or status.get("name")) if isinstance(status, dict) else None,
        "injury_status": _injury_status(payload.get("injuries")),
        "espn_team_id": espn_team_id or team_from_ref,
    }


class EspnRosterClient:
    """Polite ESPN client: one request at a time, a pause between requests, retries with backoff."""

    def __init__(self, season: Optional[int] = None, session: Optional[requests.Session] = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.season = season or current_season()
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": ESPN_USER_AGENT, "Accept": "application/json"})
        self.sleep = sleep
        self.calls: Counter = Counter()
        self._last_call = 0.0

    def _get(self, kind: str, url: str, params: Optional[dict] = None) -> dict:
        last_exc: Optional[BaseException] = None
        for attempt in range(RETRIES):
            wait = SLEEP_SECONDS - (time.monotonic() - self._last_call)
            if wait > 0:
                self.sleep(wait)
            self.calls[kind] += 1
            self._last_call = time.monotonic()
            try:
                resp = self.session.get(url, params=params or {}, timeout=TIMEOUT_SECONDS)
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
                resp.raise_for_status()
                payload = resp.json()
                if not isinstance(payload, dict):
                    raise ValueError("unexpected ESPN payload")
                return payload
            except (requests.RequestException, ValueError) as exc:
                last_exc = exc
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status is not None and 400 <= status < 500 and status != 429:
                    break  # 404 etc. will not get better
                if attempt < RETRIES - 1:
                    self.sleep(min(30.0, (2 ** attempt) * 1.5 + random.uniform(0, 0.5)))
        raise RuntimeError(f"ESPN {kind} request failed: {url}: {last_exc}")

    def team_athlete_ids(self, espn_team_id: int) -> List[int]:
        payload = self._get(
            "listing", f"{CORE_BASE}/seasons/{self.season}/teams/{espn_team_id}/athletes", {"limit": 200}
        )
        ids = [_ref_id(item.get("$ref"), "athletes") for item in payload.get("items") or []]
        return sorted({i for i in ids if i is not None})

    def athlete(self, espn_athlete_id: int) -> dict:
        return self._get("athlete", f"{CORE_BASE}/seasons/{self.season}/athletes/{espn_athlete_id}")

    def team_roster(self, espn_team_id: int) -> List[dict]:
        payload = self._get("team_roster", f"{SITE_BASE}/teams/{espn_team_id}/roster")
        return [a for a in payload.get("athletes") or [] if isinstance(a, dict) and a.get("id")]


def build_resolver():
    """Name -> NBA person id, the same matcher the ESPN box-score ingest uses for player logs."""
    try:
        import pandas as pd
        from scripts.espn_ingest import PlayerIdResolver

        path = os.path.join(ROOT_DIR, "data", "raw", "players_raw.csv")
        players = pd.read_csv(path) if os.path.exists(path) else None
        resolver = PlayerIdResolver(players)
        return lambda name, team_id: resolver.resolve(name, team_id)[0]
    except Exception as exc:
        print(f"Warning: NBA id resolver unavailable ({exc}); nba_person_id stays empty for new players")
        return lambda name, team_id: None


@dataclass
class SyncSummary:
    run_id: str
    season: int
    teams_checked: int = 0
    teams_unchanged: int = 0
    teams_changed: int = 0
    teams_seeded: int = 0
    teams_failed: List[str] = field(default_factory=list)
    players_added: int = 0
    players_moved: int = 0
    players_removed: int = 0
    players_updated: int = 0
    players_mapped: int = 0
    players_unmapped: int = 0
    calls: Dict[str, int] = field(default_factory=dict)
    dry_run: bool = False

    def as_dict(self) -> dict:
        out = dict(self.__dict__)
        out["calls_total"] = sum(self.calls.values())
        return out


class RosterSync:
    def __init__(self, client, store, resolve_nba_id=None, now: Optional[Callable[[], datetime]] = None,
                 dry_run: bool = False, refresh_details: bool = False, log=print):
        self.client = client
        self.store = store
        self.resolve_nba_id = resolve_nba_id or (lambda name, team_id: None)
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.dry_run = dry_run
        self.refresh_details = refresh_details
        self.log = log

    def _row(self, athlete: dict, espn_team_id: int, existing: Optional[dict]) -> dict:
        nba_team_id, abbr = ESPN_TEAMS[espn_team_id]
        nba_person_id = existing.get("nba_person_id") if existing else None
        if nba_person_id is None:
            nba_person_id = self.resolve_nba_id(athlete["full_name"], nba_team_id)
        row = dict(athlete)
        row.update({
            "espn_team_id": espn_team_id, "team_id": nba_team_id, "team_abbr": abbr,
            "nba_person_id": int(nba_person_id) if nba_person_id is not None else None, "on_roster": True,
        })
        return row

    def run(self, teams: Optional[Iterable[int]] = None) -> SyncSummary:
        run_id = self.now().strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
        summary = SyncSummary(run_id=run_id, season=getattr(self.client, "season", 0), dry_run=self.dry_run)
        checked_at = self.now()
        espn_ids = sorted(teams) if teams else sorted(ESPN_TEAMS)
        if not self.dry_run:
            self.store.ensure_schema()
        states = self.store.team_states()

        # Pass 1: cheap listing for every team.
        listings: Dict[int, List[int]] = {}
        unchanged: List[int] = []
        for espn_team_id in espn_ids:
            nba_team_id, abbr = ESPN_TEAMS[espn_team_id]
            summary.teams_checked += 1
            try:
                ids = self.client.team_athlete_ids(espn_team_id)
            except Exception as exc:
                summary.teams_failed.append(abbr)
                self.log(f"{abbr}: listing failed: {exc}")
                continue
            if len(ids) < MIN_ROSTER_SIZE:
                summary.teams_failed.append(abbr)
                self.log(f"{abbr}: listing has only {len(ids)} athletes; skipping so nobody is dropped")
                continue
            state = states.get(nba_team_id)
            if state and state.get("fingerprint") == fingerprint(ids) and not self.refresh_details:
                unchanged.append(nba_team_id)
                continue
            listings[espn_team_id] = ids

        summary.teams_unchanged = len(unchanged)
        summary.teams_changed = len(listings)
        if unchanged and not self.dry_run:
            self.store.touch_checked(unchanged, checked_at)

        # Where every listed athlete is this run (to tell moves from drops).
        listed_on: Dict[int, int] = {aid: tid for tid, ids in listings.items() for aid in ids}
        changes: List[dict] = []

        # Pass 2: per changed team, fetch only what is new.
        for espn_team_id, ids in listings.items():
            nba_team_id, abbr = ESPN_TEAMS[espn_team_id]
            try:
                stored_on_team = self.store.roster_ids(nba_team_id)
                listed = set(ids)
                added = listed - stored_on_team
                removed = stored_on_team - listed
                existing = self.store.players_by_ids(added | (listed if self.refresh_details else set()))
                details: Dict[int, dict] = {}
                if nba_team_id not in states and added:
                    # First sync for this team: one roster call instead of one call per player.
                    summary.teams_seeded += 1
                    for item in self.client.team_roster(espn_team_id):
                        athlete = parse_athlete(item, espn_team_id)
                        if athlete["espn_athlete_id"] in listed:
                            details[athlete["espn_athlete_id"]] = athlete
                to_fetch = (listed if self.refresh_details else added) - set(details)
                for athlete_id in sorted(to_fetch):
                    details[athlete_id] = parse_athlete(self.client.athlete(athlete_id), espn_team_id)

                team_changes: List[dict] = []
                for athlete_id in sorted(details):
                    prior = existing.get(athlete_id)
                    row = self._row(details[athlete_id], espn_team_id, prior)
                    written = self.dry_run or self.store.upsert_player(row)
                    if athlete_id in added:
                        if prior and prior.get("on_roster") and prior.get("team_id") not in (None, nba_team_id):
                            summary.players_moved += 1
                            team_changes.append({"espn_athlete_id": athlete_id, "change": "moved",
                                                 "from_team_id": prior.get("team_id"), "to_team_id": nba_team_id,
                                                 "detail": row["full_name"]})
                        else:
                            summary.players_added += 1
                            team_changes.append({"espn_athlete_id": athlete_id, "change": "added",
                                                 "to_team_id": nba_team_id, "detail": row["full_name"]})
                    elif written:
                        summary.players_updated += 1

                # Drops: only players not listed on another team in this run (moves are handled above).
                dropped = {aid for aid in removed if aid not in listed_on}
                if dropped:
                    summary.players_removed += len(dropped)
                    team_changes.extend({"espn_athlete_id": aid, "change": "removed", "from_team_id": nba_team_id}
                                        for aid in sorted(dropped))
                    if not self.dry_run:
                        self.store.detach_players(dropped, nba_team_id)
                if not self.dry_run:
                    self.store.log_changes(run_id, team_changes)
                    self.store.save_team_state(nba_team_id, espn_team_id, abbr, fingerprint(ids), len(ids),
                                               checked_at, changed=bool(team_changes) or nba_team_id not in states)
                changes.extend(team_changes)
                self.log(f"{abbr}: +{len(added)} -{len(dropped)} fetched {len(to_fetch)} players")
            except Exception as exc:
                summary.teams_failed.append(abbr)
                self.log(f"{abbr}: sync failed, fingerprint left unchanged so the next run retries: {exc}")

        # Retry the NBA id mapping for rostered players that have none (no ESPN calls; the resolver
        # can improve when players_raw.csv or nba_api's player list updates).
        if not self.dry_run:
            try:
                for row in self.store.unmapped_players():
                    nba_id = self.resolve_nba_id(row["full_name"], row["team_id"])
                    if nba_id is not None:
                        self.store.set_nba_person_id(row["espn_athlete_id"], int(nba_id))
                        summary.players_mapped += 1
                    else:
                        summary.players_unmapped += 1
            except Exception as exc:
                self.log(f"nba id mapping pass failed: {exc}")

        summary.calls = dict(getattr(self.client, "calls", {}) or {})
        return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="fetch and diff, but write nothing")
    parser.add_argument("--refresh-details", action="store_true",
                        help="refetch every rostered player's detail (jersey/position/status drift)")
    parser.add_argument("--teams", default="", help="comma-separated abbreviations, e.g. TOR,MEM")
    parser.add_argument("--season", type=int, default=None, help="ESPN season year (2026-27 = 2027)")
    args = parser.parse_args(argv)

    from api.services import prediction_store
    from api.services.roster_store import RosterStore

    if prediction_store.backend() != "postgres":
        print("No database configured (DATABASE_URL, or DEV_DATABASE_URL in .env.local). Nothing to sync into.")
        return 2

    teams = None
    if args.teams:
        wanted = {t.strip().upper() for t in args.teams.split(",") if t.strip()}
        teams = [espn for espn, (_nba, abbr) in ESPN_TEAMS.items() if abbr in wanted]

    sync = RosterSync(EspnRosterClient(season=args.season), RosterStore(), build_resolver(),
                      dry_run=args.dry_run, refresh_details=args.refresh_details)
    summary = sync.run(teams)
    print("ROSTER_SYNC_SUMMARY " + json.dumps(summary.as_dict(), sort_keys=True))
    return 1 if summary.teams_failed else 0


if __name__ == "__main__":
    sys.exit(main())
