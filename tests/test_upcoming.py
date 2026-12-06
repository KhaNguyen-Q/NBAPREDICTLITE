"""Audit M4: upcoming games expose the UTC tip-off so the client can bucket by local day."""
import pandas as pd

from api.main import _utc_iso_or_none


def test_start_time_for_espn_utc_rows():
    # BOS @ DET, 7:30 PM ET on 5 Dec 2026, stored by the ESPN ingest as UTC wall time.
    assert _utc_iso_or_none(pd.Timestamp("2026-12-06 00:30:00")) == "2026-12-06T00:30:00Z"
    assert _utc_iso_or_none(pd.Timestamp("2026-12-06T00:30:00+00:00")) == "2026-12-06T00:30:00Z"


def test_no_start_time_for_date_only_rows():
    assert _utc_iso_or_none(pd.Timestamp("2026-12-05")) is None
    assert _utc_iso_or_none(pd.NaT) is None


def test_snapshot_carries_start_time(tmp_path):
    from scripts.r2_sync import build_upcoming_snapshot

    raw = tmp_path / "data" / "raw"
    raw.mkdir(parents=True)
    (raw / "upcoming_games.csv").write_text(
        "GAME_ID,GAME_DATE,HOME_TEAM_ID,AWAY_TEAM_ID,HOME_TEAM_ABBR,AWAY_TEAM_ABBR\n"
        "401909452,2026-12-06 00:30:00,1610612765,1610612738,DET,BOS\n"
        "0022601205,2026-12-06,1610612745,1610612756,HOU,PHX\n",
        encoding="utf-8",
    )
    games = {g["game_id"]: g for g in build_upcoming_snapshot(root=tmp_path)["games"]}
    assert games["401909452"]["start_time"] == "2026-12-06T00:30:00Z"
    assert games["22601205"]["start_time"] is None
