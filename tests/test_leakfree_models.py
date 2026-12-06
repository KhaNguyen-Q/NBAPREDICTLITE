"""Step 3: leak-free game models with one calibrated home-win probability per game."""
import json
import logging
import os

import joblib
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.services import game_model
from scripts import game_training, model_promotion

ID_LIKE = ["GAME_ID", "SEASON_ID", "TEAM_ID", "HOME_TEAM_ID", "AWAY_TEAM_ID", "HOME_TEAM", "AWAY_TEAM",
           "PLAYER_ID", "GAME_DATE", "game_date_ordinal", "home_team_id", "CURRENT_LAT", "season_year"]
SAME_GAME = ["PTS", "PLUS_MINUS", "FG_PCT", "WIN", "HOME_WIN", "pts_diff", "plus_minus_diff", "home_pts"]


def synthetic_processed(n_days=900, games_per_day=3, seed=0):
    """Team rows shaped like games_with_features.csv. Home wins depend on form differences, and
    GAME_ID / SEASON_ID / TEAM_ID are built to predict the label perfectly, so a model that is allowed
    to see them will use them."""
    rng = np.random.default_rng(seed)
    rows, gid = [], 1000
    start = pd.Timestamp("2023-01-01")
    for d in range(n_days):
        date = start + pd.Timedelta(days=d)
        for _ in range(games_per_day):
            gid += 1
            home_form, away_form = rng.normal(0, 5, 2)
            p = 1 / (1 + np.exp(-(0.25 + 0.15 * (home_form - away_form))))
            home_win = int(rng.random() < p)
            for is_home, form, win in ((1, home_form, home_win), (0, away_form, 1 - home_win)):
                rows.append({
                    "SEASON_ID": 22000 + date.year if win else 22100,  # leaky by construction
                    "TEAM_ID": 1610612700 + (win * 10) + int(rng.integers(0, 10)),  # leaky by construction
                    "GAME_ID": gid * 10 + win,  # leaky by construction (and still pairs per game below)
                    "GAME_DATE": date.strftime("%Y-%m-%d"), "HOME": is_home, "IS_AWAY": 1 - is_home,
                    "WIN": float(win), "PTS": 110 + 10 * win, "PLUS_MINUS": 8.0 if win else -8.0,
                    **{f: 110 + form + rng.normal(0, 1) for f in ("pts_last5", "pts_last10")},
                    **{f: form + rng.normal(0, 1) for f in ("plus_minus_last5", "plus_minus_last10")},
                    **{f: 44 + rng.normal(0, 2) for f in ("reb_last5", "reb_last10")},
                    **{f: 25 + rng.normal(0, 2) for f in ("ast_last5", "ast_last10")},
                    **{f: 0.46 + rng.normal(0, 0.02) for f in ("fg_pct_last5", "fg_pct_last10", "fg3_pct_last5",
                                                             "fg3_pct_last10", "ft_pct_last5", "ft_pct_last10")},
                    "WIN_STREAK": float(rng.integers(0, 6)), "REST_DAYS": float(rng.choice([1, 2, 2, 3])),
                    "BACK_TO_BACK": 0, "TRAVEL_DISTANCE": 0.0 if is_home else 800.0, "TIMEZONE_SHIFT": 0.0,
                    "fatigue_index": 0.1, "INJURY_IMPACT": 0.0, "ADULT_ENTERTAINMENT_INDEX": 3,
                })
    df = pd.DataFrame(rows)
    # Pair key: both rows of a game must share GAME_ID; strip the leaky last digit for pairing.
    df["GAME_ID"] = df["GAME_ID"] // 10
    df["GAME_ID_LEAK"] = df["GAME_ID"] * 10 + df["WIN"].astype(int)
    df["SEASON_ID"] = 22000 + pd.to_datetime(df["GAME_DATE"]).dt.year
    return df


@pytest.fixture(scope="module")
def rows():
    return game_model.build_game_rows(synthetic_processed())


@pytest.fixture(scope="module")
def split(rows):
    return game_training.time_split(rows, holdout_days=200)


# --- leakage guard -------------------------------------------------------------------------------

@pytest.mark.parametrize("column", ID_LIKE + SAME_GAME + ["INJURY_IMPACT", "ADULT_ENTERTAINMENT_INDEX", "HOME"])
def test_guard_rejects_ids_dates_and_same_game_stats(column):
    with pytest.raises(game_model.LeakageError):
        game_model.assert_leak_free(["pts_last10_diff", column])


def test_guard_accepts_exactly_the_allowlist():
    assert game_model.assert_leak_free(game_model.game_feature_columns())
    assert game_model.assert_leak_free(game_model.BASELINE_COLUMNS)
    assert not game_model.leakage_problems(game_model.game_feature_columns())


def test_training_refuses_leaky_columns(split):
    from scripts.train_baseline import baseline_estimator

    with pytest.raises(game_model.LeakageError):
        game_training.fit_game_model("x", baseline_estimator(), game_model.BASELINE_COLUMNS + ["GAME_ID"], split)


def test_game_rows_never_carry_identifiers_into_features(rows):
    """Ids are in the processed data (and perfectly predictive here) but never become feature columns."""
    feature_cols = [c for c in rows.columns if c in game_model.ALLOWED_COLUMNS]
    assert set(rows.columns) - set(feature_cols) <= {"GAME_DATE", "GAME_ID", "SEASON_ID", "HOME_TEAM_ID", "AWAY_TEAM_ID", "HOME_WIN"}
    for name, trainer_columns in (("baseline", game_model.BASELINE_COLUMNS), ("full", game_model.game_feature_columns())):
        assert not game_model.leakage_problems(trainer_columns), name


@pytest.mark.parametrize("path", ["models/logistic_baseline.pkl", "models/xgb_tree_model.pkl",
                                  "models/champion_team_model.pkl", "models/automl_challenger.pkl"])
def test_checked_in_game_models_pass_the_guard(path):
    if not os.path.exists(path):
        pytest.skip(f"{path} not present")
    artifact = joblib.load(path)
    if not game_model.is_game_model(artifact):
        pytest.skip(f"{path} is a legacy team-row model")
    assert not game_model.leakage_problems(artifact["feature_columns"])
    names = list(getattr(artifact["model"], "feature_names_in_", artifact["feature_columns"]))
    assert names == artifact["feature_columns"]


def test_legacy_helper_drops_identifiers():
    from scripts.model_utils import leakage_safe_team_features

    kept = leakage_safe_team_features(synthetic_processed(n_days=5))
    assert not {"GAME_ID", "SEASON_ID", "TEAM_ID", "GAME_ID_LEAK", "HOME", "INJURY_IMPACT"} & set(kept)
    assert "pts_last10" in kept


# --- features --------------------------------------------------------------------------------------

def test_build_game_rows_pairs_home_and_away(rows):
    raw = synthetic_processed()
    assert len(rows) == raw["GAME_ID"].nunique()
    first = raw[raw["GAME_ID"] == raw["GAME_ID"].min()]
    home, away = first[first.HOME == 1].iloc[0], first[first.HOME == 0].iloc[0]
    got = rows.iloc[0]
    assert got["HOME_WIN"] == int(home["WIN"])
    assert got["pts_last10_diff"] == pytest.approx(home["pts_last10"] - away["pts_last10"])
    assert got["away_travel_distance"] == pytest.approx(800.0)


def test_serving_features_match_training_features():
    raw = synthetic_processed(n_days=3)
    rows = game_model.build_game_rows(raw)
    gid = raw["GAME_ID"].iloc[0]
    pair = raw[raw["GAME_ID"] == gid]
    served = game_model.game_features_from_rows(pair[pair.HOME == 1].iloc[0], pair[pair.HOME == 0].iloc[0])
    trained = rows[rows["GAME_ID"] == str(gid)].iloc[0]
    for column, value in served.items():
        assert trained[column] == pytest.approx(value), column


# --- probability and calibration -----------------------------------------------------------------------

@pytest.fixture(scope="module")
def baseline_artifact(split):
    from scripts.train_baseline import baseline_estimator

    return game_training.fit_game_model("logistic_baseline", baseline_estimator(), game_model.BASELINE_COLUMNS, split)


def test_single_probability_in_unit_interval(baseline_artifact, split):
    p = game_model.predict_home_win(baseline_artifact, split["test"])
    assert np.all((p > 0) & (p < 1))
    assert baseline_artifact["metrics"]["holdout"]["roc_auc"] > 0.6  # it learned form, not ids


def test_platt_calibration_fixes_overconfident_scores():
    rng = np.random.default_rng(1)
    truth = rng.uniform(0.2, 0.8, 5000)
    y = (rng.random(5000) < truth).astype(int)
    logit = np.log(truth / (1 - truth))
    raw = 1 / (1 + np.exp(-3 * logit))  # three times too confident
    cal = game_model.fit_platt(raw, y)
    calibrated = game_model.apply_calibration(cal, raw)
    assert cal["coef"] == pytest.approx(1 / 3, abs=0.06)
    assert np.mean(np.abs(calibrated - truth)) < np.mean(np.abs(raw - truth)) / 2
    assert np.all(np.diff(calibrated[np.argsort(raw)]) >= -1e-12)  # monotone: ranking unchanged


def test_holdout_is_strictly_after_training(split):
    assert split["train"]["GAME_DATE"].max() < split["calibration"]["GAME_DATE"].min()
    assert split["calibration"]["GAME_DATE"].max() < split["test"]["GAME_DATE"].min()


def test_explanations_name_only_allowed_features_and_mirror(baseline_artifact, split):
    features = split["test"][baseline_artifact["feature_columns"]].iloc[0].to_dict()
    home = game_model.explain(baseline_artifact, features)
    away = game_model.mirror_explanation(home)
    assert {r["feature"] for r in home["top_features"]} <= game_model.ALLOWED_COLUMNS
    assert home["probability_from_explanation"] + away["probability_from_explanation"] == pytest.approx(1.0)
    assert [r["direction"] for r in away["top_features"]] == ["down" if r["direction"] == "up" else "up" for r in home["top_features"]]


# --- promotion -------------------------------------------------------------------------------------

def _cand(name, score, split_id="s1"):
    return {"model_name": name, "score": score, "split_id": split_id}


def test_challenger_must_beat_baseline_by_margin():
    champ, _, reason = model_promotion.choose_champion([_cand("logistic_baseline", 0.454), _cand("xgb_tree_model", 0.452)])
    assert champ["model_name"] == "logistic_baseline" and "did not beat" in reason
    champ, _, _ = model_promotion.choose_champion([_cand("logistic_baseline", 0.454), _cand("xgb_tree_model", 0.440)])
    assert champ["model_name"] == "xgb_tree_model"


def test_challenger_on_another_holdout_is_not_compared():
    champ, _, _ = model_promotion.choose_champion([_cand("logistic_baseline", 0.454), _cand("xgb_tree_model", 0.1, "old")])
    assert champ["model_name"] == "logistic_baseline"


def test_no_baseline_means_no_promotion():
    champ, _, reason = model_promotion.choose_champion([_cand("xgb_tree_model", 0.1)])
    assert champ is None and "baseline" in reason


def test_baseline_that_cannot_beat_the_home_rate_prior_is_not_promoted():
    weak = dict(_cand("logistic_baseline", 0.50), holdout={"log_loss": 0.70}, home_rate_reference={"log_loss": 0.69})
    champ, _, reason = model_promotion.choose_champion([weak])
    assert champ is None and "prior" in reason


def test_promotion_ignores_leaky_incumbent_and_registers_game_models(tmp_path, monkeypatch, rows):
    """End to end in a scratch dir: train two models, promote, and check the champion meta."""
    monkeypatch.chdir(tmp_path)
    os.makedirs("models/registry")
    json.dump({"champion_model_name": "automl_challenger", "score": 0.30}, open("models/champion_team_model_meta.json", "w"))
    from scripts.train_baseline import train_baseline
    from scripts.train_tree_model import train_tree_model

    train_baseline(rows)
    train_tree_model(rows)
    meta = model_promotion.promote_champion_model()
    assert meta["leak_free"] and meta["kind"] == "game_win_probability"
    assert meta["promoted"] and meta["previous_champion"]["score"] == 0.30  # recorded, not a blocker
    assert meta["baseline_score"] is not None and meta["split_id"]
    assert meta["holdout"]["log_loss"] < meta["holdout_reference"]["home_rate"]["log_loss"]
    champion = joblib.load("models/champion_team_model.pkl")
    assert not game_model.leakage_problems(champion["feature_columns"])


# --- serving ---------------------------------------------------------------------------------------

def _first_game(main):
    game = main._load_upcoming_games_df().sort_values("GAME_DATE").iloc[0]
    return {"home_team_id": int(game["HOME_TEAM_ID"]), "away_team_id": int(game["AWAY_TEAM_ID"]),
            "game_id": str(game["GAME_ID"]), "model": "champion", "include_player_projection": True,
            "include_headlines": False}


def test_predict_team_serves_one_calibrated_probability(api, monkeypatch, baseline_artifact):
    monkeypatch.setattr(api, "champion_model", baseline_artifact)
    with TestClient(api.app) as client:
        body = client.post("/predict/team", json=_first_game(api)).json()
    report = body["probability_report"]
    assert report["probability_method"] == "single_game_model"
    assert 0 < report["home_win_probability"] < 1
    assert report["home_win_probability"] + report["away_win_probability"] == pytest.approx(1.0, abs=1e-6)
    assert report["calibration"]["method"] == "platt"
    for side in ("home", "away"):
        features = {r["feature"] for r in body["explainability"][side]["top_features"]}
        assert features and features <= game_model.ALLOWED_COLUMNS
    # PR #17 invariants still hold on the projection that rides along (degraded = a violated invariant).
    assert body["projection_status"] == "ready"
    for side in ("home", "away"):
        assert body["projected_player_performance"][side]["projection_status"] != "degraded"
    assert body["projection_summary"]["margin_consistent_with_win_probability"] is True


def test_serve_time_guard_refuses_leaky_game_model(api, caplog, baseline_artifact):
    leaky = dict(baseline_artifact, feature_columns=baseline_artifact["feature_columns"] + ["GAME_ID"])
    with caplog.at_level(logging.INFO, logger="court_line.team_models"):
        assert api._checked_team_model("champion", leaky) is None
        assert api._checked_team_model("champion", baseline_artifact) is baseline_artifact
    assert "refused" in caplog.text and "leakage guard passed" in caplog.text


def test_serve_time_assertion_on_matchup(api, baseline_artifact):
    leaky = dict(baseline_artifact, feature_columns=["GAME_ID"])
    row = pd.Series({"GAME_ID": 1, "pts_last10": 110.0})
    with pytest.raises(game_model.LeakageError):
        api._score_matchup("champion", leaky, row, row, 1, 2)
