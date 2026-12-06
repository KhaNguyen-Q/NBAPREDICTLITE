"""Season backfill: idempotent/resumable ESPN ingest, rest days, and the data vintage the API reports."""
import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from scripts import espn_ingest
from scripts.build_features import REST_DAYS_CAP, add_rest_days, rest_days_between
from scripts.build_inference_features import build_inference_features

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "espn_game_bos_det_20261205.json").read_text())
BOS, DET = 1610612738, 1610612765


# --- ESPN ingest -------------------------------------------------------------------------------

@pytest.fixture()
def fake_espn(monkeypatch):
    """ESPN with one completed game (BOS @ DET, 2026-12-05, trimmed to 2 players a side)."""
    calls = {"scoreboard": 0, "summary": 0}

    def get(url, params):
        if url == espn_ingest.ESPN_SCOREBOARD_URL:
            calls["scoreboard"] += 1
            return {"events": [FIXTURE["event"]] if params["dates"] == "20261205" else []}
        calls["summary"] += 1
        assert params["event"] == FIXTURE["event"]["id"]
        return FIXTURE["summary"]

    monkeypatch.setattr(espn_ingest, "_get_with_retry", get)
    monkeypatch.setattr(espn_ingest, "ESPN_INGEST_SLEEP_SECONDS", 0)
    return calls


@pytest.fixture()
def raw_dir(tmp_path):
    (tmp_path / "players_raw.csv").write_text(
        "PLAYER_ID,PLAYER_NAME,PLAYER_NAME,TEAM_ID,TEAM_ABBREVIATION,ROSTER_STATUS\n"
        '1628381,"Collins, John",John Collins,1610612765,DET,1\n'
        '202331,"George, Paul",Paul George,1610612738,BOS,1\n'
        '1629130,"Robinson, Duncan",Duncan Robinson,1610612765,DET,1\n'
        '1628369,"Tatum, Jayson",Jayson Tatum,1610612738,BOS,1\n'
    )
    return tmp_path


def _ingest(raw_dir, **kwargs):
    kwargs.setdefault("start", date(2026, 12, 4))
    kwargs.setdefault("end", date(2026, 12, 6))
    return espn_ingest.ingest(raw_dir=str(raw_dir), prediction_log_path=None, update_players=False, **kwargs)


def test_backfill_writes_both_team_rows_and_player_logs(fake_espn, raw_dir):
    summary = _ingest(raw_dir)
    games = pd.read_csv(raw_dir / "games_raw.csv")
    logs = pd.read_csv(raw_dir / "player_game_logs_raw.csv")
    assert summary["complete"] is True
    assert sorted(games["TEAM_ID"]) == [BOS, DET]
    assert dict(zip(games["TEAM_ID"], games["PTS"])) == {BOS: 117, DET: 103}
    # No NBA schedule id known for this game, so both rows share the ESPN event id.
    assert games["GAME_ID"].astype(str).unique().tolist() == [FIXTURE["event"]["id"]]
    assert len(logs) == 4 and set(logs["TEAM_ID"]) == {BOS, DET}


def test_rerun_skips_stored_games_without_summary_calls(fake_espn, raw_dir):
    _ingest(raw_dir)
    before = {name: (raw_dir / name).read_bytes() for name in ("games_raw.csv", "player_game_logs_raw.csv")}
    assert fake_espn["summary"] == 1

    summary = _ingest(raw_dir)

    assert fake_espn["summary"] == 1  # the stored game was skipped from the scoreboard alone
    assert summary["games_already_stored"] == 1
    assert summary["game_rows_added"] == 0 and summary["player_rows_added"] == 0
    for name, content in before.items():
        assert (raw_dir / name).read_bytes() == content


def test_backfill_keeps_logs_older_than_the_latest_stored_log(fake_espn, raw_dir):
    """A backfill window before already-stored dates must not drop its player logs."""
    _ingest(raw_dir)
    logs = pd.read_csv(raw_dir / "player_game_logs_raw.csv")
    later = logs.iloc[[0]].assign(GAME_DATE="2026-12-20", PLAYER_ID=999)
    pd.concat([logs, later]).to_csv(raw_dir / "player_game_logs_raw.csv", index=False)
    (raw_dir / "games_raw.csv").write_text(pd.read_csv(raw_dir / "games_raw.csv").head(0).to_csv(index=False))

    summary = _ingest(raw_dir)

    assert summary["game_rows_added"] == 2
    assert len(pd.read_csv(raw_dir / "player_game_logs_raw.csv")) == 5  # existing logs win, none dropped


def test_time_budget_stops_between_chunks_and_next_run_resumes(fake_espn, raw_dir, monkeypatch):
    clock = iter([0.0, 0.0, 100.0] + [100.0] * 20)
    monkeypatch.setattr(espn_ingest.time, "monotonic", lambda: next(clock))
    first = _ingest(raw_dir, chunk_days=1, time_budget_seconds=10)
    assert first["complete"] is False and first["resume_from"] == "2026-12-05"
    assert not (raw_dir / "games_raw.csv").exists()  # only 2026-12-04 (no games) was scanned
    monkeypatch.setattr(espn_ingest.time, "monotonic", lambda: 0.0)

    second = _ingest(raw_dir, start=date(2026, 12, 5), chunk_days=1)
    assert second["complete"] is True and second["game_rows_added"] == 2


# --- rest days ---------------------------------------------------------------------------------

def _games(rows):
    return pd.DataFrame(rows, columns=["TEAM_ID", "GAME_DATE"]).assign(GAME_DATE=lambda d: pd.to_datetime(d["GAME_DATE"]))


def test_rest_days_follow_previous_game_with_cap_for_openers():
    df = add_rest_days(_games([
        (1, "2026-04-12"),  # first game in the data
        (1, "2026-10-21"),  # season opener after the summer
        (1, "2026-10-23"),
        (1, "2026-10-24"),  # back-to-back
        (2, "2026-10-22"),
    ]))
    rest = {(r.TEAM_ID, r.GAME_DATE.strftime("%Y-%m-%d")): r.REST_DAYS for r in df.itertuples()}
    assert rest == {
        (1, "2026-04-12"): REST_DAYS_CAP,
        (1, "2026-10-21"): REST_DAYS_CAP,
        (1, "2026-10-23"): 2.0,
        (1, "2026-10-24"): 1.0,
        (2, "2026-10-22"): REST_DAYS_CAP,
    }
    assert df["REST_DAYS"].max() <= REST_DAYS_CAP


def test_rest_days_between_matches_training_rule():
    assert rest_days_between(None, pd.Timestamp("2026-12-06")) == REST_DAYS_CAP
    assert rest_days_between(pd.Timestamp("2026-12-05"), pd.Timestamp("2026-12-06")) == 1.0
    assert rest_days_between(pd.Timestamp("2026-04-12"), pd.Timestamp("2026-10-21")) == REST_DAYS_CAP


# --- inference features: rest, rolling windows, data vintage -------------------------------------

@pytest.fixture()
def inference_inputs(tmp_path):
    rows = []
    for team, dates, pts in ((BOS, ["2026-11-28", "2026-11-30", "2026-12-02"], [100, 110, 120]),
                             (DET, ["2026-12-01", "2026-12-05"], [90, 130])):
        for i, (d, p) in enumerate(zip(dates, pts)):
            prev = pts[:i]
            rows.append({"GAME_ID": f"40190{team % 100}{i}", "SEASON_ID": 22026, "TEAM_ID": team, "GAME_DATE": d,
                         "PTS": p, "WIN": int(p >= 110), "pts_last10": sum(prev) / len(prev) if prev else p,
                         "REST_DAYS": 2.0, "TRAVEL_KM": 0.0, "TZ_DIFF": 0.0})
    processed = tmp_path / "processed.csv"
    pd.DataFrame(rows).to_csv(processed, index=False)
    upcoming = tmp_path / "upcoming.csv"
    pd.DataFrame([
        # 00:30 UTC on Dec 7 is a 7:30 pm ET tip on Dec 6.
        {"GAME_ID": "401910100", "GAME_DATE": "2026-12-07T00:30:00Z", "HOME_TEAM_ID": DET, "AWAY_TEAM_ID": BOS},
        {"GAME_ID": "401910101", "GAME_DATE": "2026-12-08T00:00:00Z", "HOME_TEAM_ID": BOS, "AWAY_TEAM_ID": DET},
    ]).to_csv(upcoming, index=False)
    out = tmp_path / "inference.csv"
    build_inference_features(processed_path=str(processed), upcoming_path=str(upcoming),
                             injuries_path=str(tmp_path / "none.csv"), output_path=str(out))
    return pd.read_csv(out, dtype={"GAME_ID": str})


def _row(inf, game_id, team):
    return inf[(inf["GAME_ID"] == game_id) & (inf["TEAM_ID"] == team)].iloc[0]


def test_inference_rest_days_use_last_completed_then_scheduled_game(inference_inputs):
    assert _row(inference_inputs, "401910100", BOS)["REST_DAYS"] == 4.0  # Dec 2 -> Dec 6 (ET)
    assert _row(inference_inputs, "401910100", DET)["REST_DAYS"] == 1.0
    assert _row(inference_inputs, "401910100", DET)["BACK_TO_BACK"] == 1.0
    # The Dec 7 (ET) rematch rests from the Dec 6 game in the schedule, not the last completed game.
    assert _row(inference_inputs, "401910101", BOS)["REST_DAYS"] == 1.0
    assert _row(inference_inputs, "401910101", DET)["REST_DAYS"] == 1.0


def test_inference_rolling_windows_include_latest_completed_game(inference_inputs):
    assert _row(inference_inputs, "401910100", BOS)["pts_last10"] == pytest.approx(110.0)  # 100, 110, 120
    assert _row(inference_inputs, "401910100", DET)["pts_last10"] == pytest.approx(110.0)  # 90, 130


def test_inference_rows_carry_data_vintage(inference_inputs):
    assert set(inference_inputs["FEATURE_AS_OF_DATE"]) == {"2026-12-05"}
    assert _row(inference_inputs, "401910100", BOS)["TEAM_LAST_GAME_DATE"] == "2026-12-02"
    assert _row(inference_inputs, "401910100", DET)["TEAM_LAST_GAME_DATE"] == "2026-12-05"


def test_api_feature_as_of_date_is_data_vintage_not_game_date():
    import api.main as main

    home = pd.Series({"GAME_DATE": "2026-12-10", "FEATURE_AS_OF_DATE": "2026-12-05", "TEAM_LAST_GAME_DATE": "2026-12-03"})
    away = pd.Series({"GAME_DATE": "2026-12-10", "FEATURE_AS_OF_DATE": "2026-12-05", "TEAM_LAST_GAME_DATE": "2026-12-05"})
    assert main._feature_vintage(home, away) == {
        "feature_as_of_date": "2026-12-05", "home_last_game_date": "2026-12-03", "away_last_game_date": "2026-12-05",
    }
    # Inference files from before this change carry only the upcoming GAME_DATE: report nothing, not that date.
    legacy = pd.Series({"GAME_DATE": "2026-12-10"})
    assert main._feature_vintage(legacy, legacy)["feature_as_of_date"] is None


# --- pipeline wiring -----------------------------------------------------------------------------

def test_fast_profile_ingests_results_and_rebuilds_features_by_default():
    pytest.importorskip("apscheduler")  # batch-only dependency
    from scripts.update_pipeline import _pipeline_steps_for_profile

    names = [name for name, _ in _pipeline_steps_for_profile("fast", fast_ingest=True)]
    assert names[:2] == ["ingest_results", "build_features"]
    assert names.index("build_features") < names.index("build_inference_features")
    assert "ingest_results" not in [name for name, _ in _pipeline_steps_for_profile("fast", fast_ingest=False)]
