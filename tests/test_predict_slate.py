"""GET /predict/slate scores the upcoming board in one request for the Top Predictions widget."""
import json

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from tests.test_predict_team import _fake_player_artifact


def _games_with_features(main):
    upcoming = main._load_upcoming_games_df()
    inference = main._load_inference_features_df()
    if inference.empty:
        return pd.DataFrame()
    ids = set(inference["GAME_ID"].astype(str))
    return upcoming[upcoming["GAME_ID"].astype(str).isin(ids)].sort_values("GAME_DATE")


@pytest.fixture()
def slate_client(api, monkeypatch):
    monkeypatch.setattr(api, "player_projection_artifact", _fake_player_artifact())
    with TestClient(api.app) as client:
        yield client, api


def test_slate_links_each_recommendation_to_that_games_teams(slate_client):
    client, api = slate_client
    response = client.get("/predict/slate?model=champion&limit=20")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["logged"] is False
    assert body["model"] == "champion"
    assert body["games"], "expected at least one scorable upcoming game"
    assert len(body["games"]) >= 1
    recs = 0
    for game in body["games"]:
        assert game["home_team_id"] != game["away_team_id"]
        rec = game.get("top_recommendation")
        if not rec:
            continue
        recs += 1
        assert rec["game_id"] == game["game_id"]
        assert rec["home_team_id"] == game["home_team_id"]
        assert rec["away_team_id"] == game["away_team_id"]
        assert rec["team_id"] in (game["home_team_id"], game["away_team_id"])
        if rec.get("team_side") == "home":
            assert rec["team_id"] == game["home_team_id"]
        if rec.get("team_side") == "away":
            assert rec["team_id"] == game["away_team_id"]
        assert rec.get("player_name")
        assert rec.get("stat") in {"PTS", "REB", "AST"}
    assert recs >= 1, "fake player model should produce at least one top recommendation"


def test_slate_does_not_write_the_prediction_log(slate_client):
    client, api = slate_client
    before = len(api._test_logged)
    response = client.get("/predict/slate?model=champion")
    assert response.status_code == 200, response.text
    assert len(api._test_logged) == before
    assert response.json()["logged"] is False


def test_slate_skips_games_missing_inference_features(slate_client, monkeypatch):
    client, api = slate_client
    first = client.get("/predict/slate?model=champion&limit=20")
    assert first.status_code == 200
    scored = {g["game_id"] for g in first.json()["games"]}
    assert scored

    real = api._inference_team_row
    drop_id = next(iter(scored))

    def _hide(df, game_id, team_id, _drop=drop_id, _real=real):
        if str(game_id) == str(_drop):
            return None
        return _real(df, game_id, team_id)

    monkeypatch.setattr(api, "_inference_team_row", _hide)
    api.CACHE._store.clear()
    second = client.get("/predict/slate?model=champion&limit=20")
    assert second.status_code == 200, second.text
    body = second.json()
    returned = {g["game_id"] for g in body["games"]}
    assert drop_id not in returned
    assert body["skipped"] >= 1


def test_slate_totals_come_from_projection_summary_not_row_index(slate_client):
    client, api = slate_client
    body = client.get("/predict/slate?model=champion&limit=20").json()
    with_totals = [g for g in body["games"] if g.get("projection_summary")]
    assert with_totals, "expected projected team totals from the player projections"
    totals = []
    for idx, game in enumerate(with_totals):
        summary = game["projection_summary"]
        home = float(summary["home_points"])
        away = float(summary["away_points"])
        total = home + away
        # The old widget invented 190 + ((idx * 7) % 20) + 0.5
        fabricated = 190 + ((idx * 7) % 20) + 0.5
        assert abs(total - fabricated) > 0.05 or abs(home - 95) > 1
        assert "over_odds" not in game and "under_odds" not in game
        assert "Over -110" not in json.dumps(game)
        totals.append(total)
        assert home > 0 and away > 0
    # Totals are real model outputs; they must not be the index formula for every row.
    invented = [190 + ((i * 7) % 20) + 0.5 for i in range(len(with_totals))]
    assert totals != invented


def test_slate_is_publicly_cacheable(slate_client):
    client, api = slate_client
    response = client.get("/predict/slate?model=champion&limit=5")
    assert response.status_code == 200
    assert "max-age" in response.headers.get("cache-control", "").lower()
    assert "public" in response.headers.get("cache-control", "").lower()
