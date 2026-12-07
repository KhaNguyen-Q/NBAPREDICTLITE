"""Re-audit fixes: per-game probability ranges, an honest Champion/Baseline picker, ESPN logo codes."""
import copy

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.services import game_model
from tests.test_leakfree_models import baseline_artifact, rows, split, synthetic_processed  # noqa: F401  (fixtures)


def _frame(artifact, **overrides):
    features = {c: float(artifact["feature_medians"][c]) for c in artifact["feature_columns"]}
    features.update(overrides)
    return pd.DataFrame([features])


# --- per-game interval ------------------------------------------------------------------------------

def test_training_stores_the_uncertainty_summary(baseline_artifact):
    u = baseline_artifact["uncertainty"]
    assert u["calibration_rmse"] >= 0 and u["calibration_rows"] > 100
    k = len(baseline_artifact["feature_columns"]) + 1
    assert len(u["param_cov"]) == k and len(u["platt_cov"]) == 2


def test_interval_depends_on_the_game(baseline_artifact):
    typical = _frame(baseline_artifact)
    unusual = _frame(baseline_artifact, pts_last10_diff=25.0, plus_minus_last10_diff=-18.0, home_rest_days=9.0)
    results = []
    for features in (typical, unusual):
        p = float(game_model.predict_home_win(baseline_artifact, features)[0])
        results.append((p, game_model.probability_interval(baseline_artifact, features, p)))
    for p, iv in results:
        assert 0 < iv["low"] < p < iv["high"] < 1
    # A feature combination far from the training data is less certain than a typical game.
    assert results[1][1]["components"]["parameter"] > results[0][1]["components"]["parameter"]
    assert results[1][1]["logit_se"] != results[0][1]["logit_se"]


def test_interval_grows_with_model_disagreement(baseline_artifact):
    features = _frame(baseline_artifact)
    p = float(game_model.predict_home_win(baseline_artifact, features)[0])
    alone = game_model.probability_interval(baseline_artifact, features, p)
    split_opinion = game_model.probability_interval(baseline_artifact, features, p, other_probs=[p - 0.15])
    assert (split_opinion["high"] - split_opinion["low"]) > (alone["high"] - alone["low"])
    assert alone["components"]["disagreement"] == 0.0


def test_artifacts_trained_before_the_summary_existed_still_get_a_real_interval(baseline_artifact):
    old = {k: v for k, v in baseline_artifact.items() if k != "uncertainty"}
    features = _frame(old)
    p = float(game_model.predict_home_win(old, features)[0])
    iv = game_model.probability_interval(old, features, p)
    assert 0 < iv["low"] < p < iv["high"] < 1
    assert iv["components"]["platt"] > 0 and iv["components"]["calibration"] > 0


def test_served_interval_is_not_the_old_constant(api):
    """The audit saw calibrated_halfwidth 0.35 on every game; now it follows each game."""
    games = api._load_upcoming_games_df().sort_values("GAME_DATE").head(8)
    widths = set()
    with TestClient(api.app) as client:
        for _, g in games.iterrows():
            r = client.post("/predict/team", json={
                "home_team_id": int(g.HOME_TEAM_ID), "away_team_id": int(g.AWAY_TEAM_ID), "game_id": str(g.GAME_ID),
                "model": "champion", "include_player_projection": False, "include_headlines": False,
            }).json()["probability_report"]
            assert r["interval_method"] == "logit_se_per_game"
            assert r["home_win_ci_low"] < r["home_win_probability"] < r["home_win_ci_high"]
            assert r["calibrated_halfwidth"] != 0.35 and r["calibrated_halfwidth"] < 0.3
            widths.add(r["calibrated_halfwidth"])
    assert len(widths) >= 5


# --- champion vs baseline ---------------------------------------------------------------------------

def test_champion_that_is_the_baseline_is_listed_once(api, monkeypatch, baseline_artifact):
    monkeypatch.setattr(api, "baseline_model", baseline_artifact)
    monkeypatch.setattr(api, "champion_model", copy.deepcopy(baseline_artifact))
    catalog = api._model_catalog()
    by_id = {m["id"]: m for m in catalog["models"]}
    assert by_id["baseline"]["same_as"] == "champion" and by_id["champion"]["same_as"] is None
    assert by_id["tree"]["same_as"] is None or by_id["tree"]["model_name"] != by_id["champion"]["model_name"]


def test_a_distinct_champion_is_listed_separately(api, monkeypatch, baseline_artifact):
    other = {**copy.deepcopy(baseline_artifact), "model_name": "automl_logreg_l2", "trained_at": "2030-01-01T00:00:00+00:00"}
    monkeypatch.setattr(api, "baseline_model", baseline_artifact)
    monkeypatch.setattr(api, "champion_model", other)
    by_id = {m["id"]: m for m in api._model_catalog()["models"]}
    assert by_id["champion"]["same_as"] is None and by_id["baseline"]["same_as"] is None
    assert by_id["champion"]["label"].startswith("AutoML")


def test_duplicate_champion_does_not_count_as_a_second_opinion(api, monkeypatch, baseline_artifact):
    monkeypatch.setattr(api, "baseline_model", baseline_artifact)
    monkeypatch.setattr(api, "champion_model", copy.deepcopy(baseline_artifact))
    monkeypatch.setattr(api, "tree_model", None)  # only the two identical models are left
    game = api._load_upcoming_games_df().sort_values("GAME_DATE").iloc[0]
    with TestClient(api.app) as client:
        r = client.post("/predict/team", json={
            "home_team_id": int(game.HOME_TEAM_ID), "away_team_id": int(game.AWAY_TEAM_ID), "game_id": str(game.GAME_ID),
            "model": "champion", "include_player_projection": False, "include_headlines": False,
        }).json()["probability_report"]
    assert r["num_models"] == 1 and r["model_spread_std"] == 0.0
    assert r["interval_components"]["disagreement"] == 0.0


def test_models_endpoint_is_public_and_light(api):
    with TestClient(api.app) as client:
        res = client.get("/models")
    assert res.status_code == 200 and "max-age" in res.headers["cache-control"]
    assert {"id", "label", "same_as"} <= set(res.json()["models"][0])
