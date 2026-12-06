"""POST /predict/team must answer quickly, even when player projections or headlines are slow."""
import json
import threading
import time

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.services import frame_cache


class _ConstantPlayerModel:
    def predict(self, X):
        return np.tile([12.0, 5.0, 3.0], (len(X), 1))


def _fake_player_artifact():
    with open("models/registry/player_projection_model_20261126_023105.json", encoding="utf-8") as fh:
        feature_columns = json.load(fh)["feature_columns"]
    return {"model": _ConstantPlayerModel(), "feature_columns": feature_columns, "target_columns": ["PTS", "REB", "AST"]}


def _first_game(main):
    game = main._load_upcoming_games_df().sort_values("GAME_DATE").iloc[0]
    return {
        "home_team_id": int(game["HOME_TEAM_ID"]),
        "away_team_id": int(game["AWAY_TEAM_ID"]),
        "game_id": str(game["GAME_ID"]),
        "model": "champion",
        "include_player_projection": True,
        "include_headlines": True,
    }


def test_player_projection_parses_each_csv_once(api, monkeypatch):
    """Regression: the model path re-read games_with_features.csv twice per rostered player."""
    monkeypatch.setattr(api, "player_projection_artifact", _fake_player_artifact())
    parsed = []
    real_read_csv = pd.read_csv
    monkeypatch.setattr(frame_cache.pd, "read_csv", lambda path, **kw: parsed.append(str(path)) or real_read_csv(path, **kw))

    with TestClient(api.app) as client:
        response = client.post("/predict/team", json=_first_game(api))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["projection_status"] == "ready"
    assert body["projected_player_performance"]["home"]["players"]
    assert body["projected_player_performance"]["home"]["projection_status"] == "player_model"
    # pd.read_csv is patched globally, so small direct reads show up too; the heavy
    # artifacts on the projection path must each be parsed exactly once.
    for heavy in (api.PROCESSED_DATA_PATH, api.PLAYER_LOGS_PATH, api.PLAYERS_RAW_PATH):
        assert parsed.count(heavy) == 1, (heavy, parsed)


def test_slow_projection_returns_probability_then_fills_cache(api, monkeypatch):
    release = threading.Event()
    real_compute = api._compute_projected_player_performance

    def slow_compute(*args):
        release.wait(5)
        return real_compute(*args)

    monkeypatch.setattr(api, "_compute_projected_player_performance", slow_compute)
    monkeypatch.setattr(api, "PLAYER_PROJECTION_TIMEOUT_SECONDS", 0.3)
    payload = _first_game(api)

    with TestClient(api.app) as client:
        started = time.monotonic()
        first = client.post("/predict/team", json=payload)
        elapsed = time.monotonic() - started
        assert first.status_code == 200, first.text
        assert elapsed < 3
        body = first.json()
        assert body["projection_status"] == "pending"
        assert body["probability_report"]["home_win_probability"] > 0
        assert body["projected_player_performance"]["home"]["players"] == []

        release.set()
        deadline = time.monotonic() + 5
        while api._inflight_projections and time.monotonic() < deadline:
            time.sleep(0.05)
        second = client.post("/predict/team", json=payload)
        assert second.json()["projection_status"] == "ready"
        assert second.json()["projected_player_performance"]["home"]["players"]


def test_slow_headlines_do_not_block(api, monkeypatch):
    def hanging_fetch(*_args, **_kwargs):
        time.sleep(3)
        return [{"title": "late"}]

    monkeypatch.setattr(api, "_fetch_game_headlines", hanging_fetch)
    monkeypatch.setattr(api, "HEADLINES_TIMEOUT_SECONDS", 0.3)
    payload = dict(_first_game(api), include_player_projection=False)

    with TestClient(api.app) as client:
        started = time.monotonic()
        response = client.post("/predict/team", json=payload)
    assert response.status_code == 200
    assert time.monotonic() - started < 2.5
    assert response.json()["advisory"]["recent_headlines"] == []


@pytest.mark.parametrize("log_prediction,expected", [(True, 1), (False, 0)])
def test_log_prediction_flag(api, log_prediction, expected):
    payload = dict(_first_game(api), include_player_projection=False, include_headlines=False, log_prediction=log_prediction)
    with TestClient(api.app) as client:
        assert client.post("/predict/team", json=payload).status_code == 200
    assert len(api._test_logged) == expected
