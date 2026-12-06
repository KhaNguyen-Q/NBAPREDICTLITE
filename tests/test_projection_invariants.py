"""Projection invariants from the Dec 6 audit: impossible stat lines, 22-man rosters,
margin vs win-probability contradictions, and identifier columns used as model features."""
import copy
import json
import os

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from api.services import projection_math as pm

UNCERTAINTY = {"z_value": 1.28, "minutes_rmse": 6.0, "PTS_rmse": 5.0, "REB_rmse": 2.0, "AST_rmse": 1.5}


def _player(i, minutes, pts, reb=4.0, ast=3.0, **extra):
    row = {
        "player_id": i, "player_name": f"P{i}", "availability": "Available",
        "projected_minutes": minutes, "projected_points": pts,
        "projected_rebounds": reb, "projected_assists": ast,
        # Stale intervals computed before normalization (they must be replaced).
        "projected_minutes_ci_low": 0.0, "projected_minutes_ci_high": 99.0,
        "projected_points_ci_low": 0.0, "projected_points_ci_high": 99.0,
        "projected_rebounds_ci_low": 0.0, "projected_rebounds_ci_high": 99.0,
        "projected_assists_ci_low": 0.0, "projected_assists_ci_high": 99.0,
    }
    row.update(extra)
    return row


def _block(players, status="player_model"):
    return {"players": players, "projection_status": status}


def _finalize(players, team_row=None):
    return pm.finalize_block(_block(players), team_row, UNCERTAINTY)


def _tor_like():
    """TOR on 11/24: single-game team scoring leaked in, so rates sum to ~130 pts."""
    mins = [34, 33, 31, 30, 28, 26, 24, 22, 20, 18, 12, 8, 4]
    return [_player(i, m, m * 0.54, reb=m * 0.2, ast=m * 0.13) for i, m in enumerate(mins)]


def _mem_like():
    """MEM: 22 players listed, each with 14-30 predicted minutes (sum ~470), Ja at 19.5 pts."""
    players = [_player(0, 14.84, 19.53, reb=3.9, ast=5.0)]
    players += [_player(i, 14.8 - 0.3 * i, 6.0, reb=3.0, ast=1.5) for i in range(1, 22)]
    return players


# ---- the six invariants -------------------------------------------------------------

@pytest.mark.parametrize("builder", [_tor_like, _mem_like])
def test_points_equal_shooting_line(builder):
    t = _finalize(builder())["totals"]
    assert t["points"] == 2 * t["fgm"] + t["fg3m"] + t["ftm"]


@pytest.mark.parametrize("builder", [_tor_like, _mem_like])
def test_rebounds_split_adds_up(builder):
    t = _finalize(builder())["totals"]
    assert t["oreb"] + t["dreb"] == t["rebounds"]


@pytest.mark.parametrize("builder", [_tor_like, _mem_like])
def test_assists_never_exceed_fgm(builder):
    t = _finalize(builder())["totals"]
    assert t["assists"] <= t["fgm"]


def test_assist_heavy_inputs_are_capped_to_fgm():
    players = [_player(i, 24, 11.0, ast=9.0) for i in range(10)]
    t = _finalize(players)["totals"]
    assert t["assists"] <= t["fgm"]


@pytest.mark.parametrize("builder", [_tor_like, _mem_like])
def test_team_minutes_are_240_and_made_not_above_attempted(builder):
    block = _finalize(builder())
    t = block["totals"]
    assert t["minutes"] == pytest.approx(240.0, abs=0.1)
    assert sum(p["projected_minutes"] for p in block["players"]) == pytest.approx(240.0, abs=0.1)
    assert t["fgm"] <= t["fga"] and t["fg3m"] <= t["fg3a"] and t["ftm"] <= t["fta"]
    assert t["fg3m"] <= t["fgm"]


@pytest.mark.parametrize("builder", [_tor_like, _mem_like])
def test_totals_equal_player_sums_and_points_in_range(builder):
    block = _finalize(builder())
    t = block["totals"]
    for key, label in (("projected_points", "points"), ("projected_rebounds", "rebounds"), ("projected_assists", "assists")):
        assert sum(p[key] for p in block["players"]) == pytest.approx(t[label], abs=0.05)
    assert pm.POINTS_MIN <= t["points"] <= pm.POINTS_MAX


# ---- repro cases --------------------------------------------------------------------

def test_tor_repro_is_a_possible_nba_score_and_not_degraded():
    block = _finalize(_tor_like())
    assert block["totals"]["points"] <= 135
    assert "invariant_violations" not in block
    assert block["projection_status"] == "player_model"


def test_mem_repro_rotation_cap_minutes_and_player_scale():
    block = _finalize(_mem_like())
    active = [p for p in block["players"] if p["projected_minutes"] > 0]
    assert len(active) == pm.ROTATION_SIZE
    assert all(p["projected_minutes"] <= pm.MINUTES_CAP + 1e-6 for p in active)
    ja = next(p for p in block["players"] if p["player_id"] == 0)
    # Stats scale with minutes: points per minute is preserved when minutes grow.
    assert ja["projected_points"] / ja["projected_minutes"] == pytest.approx(19.53 / 14.84, rel=0.03)
    assert ja["projected_minutes"] > 14.84
    # Bench beyond the rotation contributes nothing.
    benched = [p for p in block["players"] if p["projected_minutes"] == 0]
    assert len(benched) == 12 and all(p["projected_points"] == 0 for p in benched)


def test_confidence_intervals_are_recomputed_after_normalization():
    block = _finalize(_mem_like())
    for p in block["players"]:
        if p["projected_minutes"] <= 0:
            continue
        for stat in ("projected_minutes", "projected_points", "projected_rebounds", "projected_assists"):
            assert p[f"{stat}_ci_low"] <= p[stat] <= p[f"{stat}_ci_high"], (p["player_name"], stat)
    ja = next(p for p in block["players"] if p["player_id"] == 0)
    # The stale 0-99 interval was replaced by one centred on the new estimate.
    assert ja["projected_minutes_ci_low"] > 0.0
    assert ja["projected_minutes_ci_high"] - ja["projected_minutes"] == pytest.approx(
        min(pm.MINUTES_CAP_CI - ja["projected_minutes"], 1.28 * 6.0), abs=0.02)


def test_minutes_fit_hits_target_with_cap():
    out = pm.fit_minutes([40, 38, 36, 30, 28, 20, 10, 5, 5, 5])
    assert sum(out) == pytest.approx(240.0, abs=0.05)
    assert max(out) <= pm.MINUTES_CAP + 1e-9


def test_out_players_get_no_minutes():
    players = _tor_like()
    players[0]["availability"] = "Out"
    block = _finalize(players)
    assert block["players"][0]["projected_minutes"] == 0


# ---- degraded status ----------------------------------------------------------------

def test_violation_downgrades_projection_status():
    block = _finalize(_tor_like())
    block["totals"]["oreb"] += 5
    checked = pm.apply_checks(block)
    assert checked["projection_status"] == "degraded"
    assert "rebounds_vs_oreb_dreb" in checked["invariant_violations"]
    assert "consistency checks" in checked["coverage_note"]


def test_degraded_status_recovers_when_fixed():
    block = _finalize(_tor_like())
    block["totals"]["points"] += 40
    assert pm.apply_checks(block)["projection_status"] == "degraded"
    block["totals"]["points"] -= 40
    assert pm.apply_checks(block)["projection_status"] == "player_model"


@pytest.mark.parametrize("mutate, expected", [
    (lambda t: t.update(assists=t["fgm"] + 3), "assists_exceed_fgm"),
    (lambda t: t.update(points=150.0), "team_points_out_of_range"),
    (lambda t: t.update(minutes=225.0), "team_minutes_not_240"),
    (lambda t: t.update(fga=t["fgm"] - 1), "made_exceeds_attempted"),
    (lambda t: t.update(points=t["points"] + 2), "points_vs_shooting"),
])
def test_each_invariant_is_detected(mutate, expected):
    block = _finalize(_tor_like())
    mutate(block["totals"])
    assert expected in pm.invariant_violations(block)


# ---- margin vs win probability ------------------------------------------------------

def _two_sided(home_bias=1.0):
    mins = [34, 33, 31, 30, 28, 26, 24, 22, 20, 18]
    home = _finalize([_player(i, m, m * 0.46, reb=m * 0.2, ast=m * 0.13) for i, m in enumerate(mins)])
    away = _finalize([_player(i, m, m * 0.46 * home_bias, reb=m * 0.2, ast=m * 0.13) for i, m in enumerate(mins)])
    return {"home": home, "away": away}


@pytest.mark.parametrize("home_prob", [0.676, 0.55, 0.50, 0.45, 0.21, 0.815])
@pytest.mark.parametrize("home_bias", [0.85, 1.15])
def test_margin_sign_follows_win_probability(home_prob, home_bias):
    aligned = pm.align_to_win_probability(_two_sided(home_bias), home_prob)
    margin = aligned["home"]["totals"]["points"] - aligned["away"]["totals"]["points"]
    if home_prob > 0.505:
        assert margin > 0
    elif home_prob < 0.495:
        assert margin < 0
    for side in ("home", "away"):
        assert aligned[side]["projection_status"] != "degraded", aligned[side].get("invariant_violations")
        assert pm.invariant_violations(aligned[side]) == []


@pytest.mark.parametrize("points_per_minute", [0.545, 0.36])  # ~131 and ~86 points per team before the split
@pytest.mark.parametrize("home_prob", [0.21, 0.815])
def test_wide_margin_on_extreme_totals_stays_in_points_range(points_per_minute, home_prob):
    """A 10-point margin on a 262-point (or 172-point) game must not push a team past 135 (or under 85)."""
    mins = [34, 33, 31, 30, 28, 26, 24, 22, 20, 18]
    side = lambda: _finalize([_player(i, m, m * points_per_minute, reb=m * 0.2, ast=m * 0.1) for i, m in enumerate(mins)])
    aligned = pm.align_to_win_probability({"home": side(), "away": side()}, home_prob)
    margin = aligned["home"]["totals"]["points"] - aligned["away"]["totals"]["points"]
    assert margin == pm.margin_for_probability(home_prob)
    for block in aligned.values():
        assert pm.POINTS_MIN <= block["totals"]["points"] <= pm.POINTS_MAX
        assert pm.invariant_violations(block) == []


def test_align_keeps_input_unchanged_and_preserves_combined_total():
    original = _two_sided()
    before = copy.deepcopy(original)
    aligned = pm.align_to_win_probability(original, 0.7)
    assert original == before
    total_before = original["home"]["totals"]["points"] + original["away"]["totals"]["points"]
    total_after = aligned["home"]["totals"]["points"] + aligned["away"]["totals"]["points"]
    assert abs(total_after - total_before) <= 1


# ---- identifier features --------------------------------------------------------------

FEATURES = ["GAME_ID", "SEASON_ID", "pts_last10", "plus_minus_last10"]


def _fit_pipeline(model_cls=LogisticRegression):
    rng = np.random.default_rng(0)
    X = pd.DataFrame({
        "GAME_ID": rng.integers(21_900_000, 22_500_000, 400).astype(float),
        "SEASON_ID": rng.choice([22023.0, 22024.0], 400),
        "pts_last10": rng.normal(112, 6, 400),
        "plus_minus_last10": rng.normal(0, 5, 400),
    })
    y = (X["plus_minus_last10"] + rng.normal(0, 3, 400) > 0).astype(int)
    pipe = Pipeline([("imputer", SimpleImputer()), ("scaler", StandardScaler()), ("model", model_cls())])
    pipe.fit(X[FEATURES], y)
    return pipe, X


def test_champion_identifiers_neutralized_to_scaler_mean(api):
    pipe, X = _fit_pipeline()
    api._NEUTRAL_IDENTIFIER_CACHE.clear()
    row = pd.Series({"GAME_ID": 401937104.0, "SEASON_ID": 22025.0, "pts_last10": 110.0, "plus_minus_last10": 2.0})
    feats = api._model_features_from_team_row(pipe, row, team_id=1, home_team_id=1, away_team_id=2, is_home=True)
    scaler = pipe.named_steps["scaler"]
    assert feats["GAME_ID"] == pytest.approx(scaler.mean_[0])
    assert feats["SEASON_ID"] == pytest.approx(scaler.mean_[1])
    assert feats["pts_last10"] == 110.0  # real features untouched
    # Scaled value of the identifier is exactly 0, so it contributes nothing to the logit.
    scaled = scaler.transform(pd.DataFrame([feats])[FEATURES])
    assert scaled[0, 0] == pytest.approx(0.0, abs=1e-9) and scaled[0, 1] == pytest.approx(0.0, abs=1e-9)


def test_probability_ignores_serve_time_game_id(api):
    pipe, _ = _fit_pipeline()
    api._NEUTRAL_IDENTIFIER_CACHE.clear()
    probs = []
    for gid in (22_100_000.0, 401937104.0, 9.9e9):
        row = pd.Series({"GAME_ID": gid, "SEASON_ID": 22025.0, "pts_last10": 110.0, "plus_minus_last10": 2.0})
        feats = api._model_features_from_team_row(pipe, row, 1, 1, 2, True)
        probs.append(float(pipe.predict_proba(pd.DataFrame([feats])[FEATURES])[0, 1]))
    assert max(probs) - min(probs) < 1e-9


def test_tree_identifiers_use_training_median(api, monkeypatch, tmp_path):
    from xgboost import XGBClassifier

    train = pd.DataFrame({"GAME_ID": [10.0, 20.0, 30.0, 1000.0], "SEASON_ID": [22023.0, 22024.0, 22024.0, 22025.0]})
    path = tmp_path / "train.csv"
    train.to_csv(path, index=False)
    monkeypatch.setattr(api, "PROCESSED_DATA_PATH", str(path))
    api.frame_cache.clear()
    X = pd.DataFrame({"GAME_ID": [1.0, 2.0, 3.0, 4.0] * 5, "SEASON_ID": [1.0] * 20, "pts_last10": np.arange(20.0), "plus_minus_last10": np.arange(20.0)[::-1]})
    tree = XGBClassifier(n_estimators=2).fit(X[FEATURES], [0, 1] * 10)
    api._NEUTRAL_IDENTIFIER_CACHE.clear()
    values = api._neutral_identifier_values(tree)
    assert values["GAME_ID"] == pytest.approx(25.0)
    assert values["SEASON_ID"] == pytest.approx(22024.0)


def test_models_without_identifier_features_are_untouched(api):
    class Plain:
        feature_names_in_ = np.array(["pts_last10", "plus_minus_last10"])

    api._NEUTRAL_IDENTIFIER_CACHE.clear()
    assert api._neutral_identifier_values(Plain()) == {}


# ---- typo + opponent factors ----------------------------------------------------------

def test_recent_form_games_count_is_read_from_games_count(api):
    form = api._recent_player_form_lookup(1610612761)
    assert form, "TOR logs should produce form rows"
    assert all("games_count" in v and "game_count" not in v for v in form.values())
    assert any(v["games_count"] > 0 for v in form.values())
    projection = api._player_projection_for_team(
        1610612761, pd.Series({"pts_last10": 112.0, "reb_last10": 44.0, "ast_last10": 25.0}))
    assert any(p["form_games"] > 0 for p in projection["players"])


def test_opponent_factors_pair_rows_by_game_id(api):
    api._OPPONENT_FACTOR_CACHE.clear()
    factors = api._opponent_adjustment_factors(1610612761)
    assert factors["source"] not in ("missing_columns", "missing_processed", "read_error")
    for key in ("points_factor", "rebounds_factor", "assists_factor"):
        assert 0.9 <= factors[key] <= 1.1


# ---- end to end -------------------------------------------------------------------------

def _first_game(main):
    game = main._load_upcoming_games_df().sort_values("GAME_DATE").iloc[0]
    return {
        "home_team_id": int(game["HOME_TEAM_ID"]), "away_team_id": int(game["AWAY_TEAM_ID"]),
        "game_id": str(game["GAME_ID"]), "model": "champion",
        "include_player_projection": True, "include_headlines": False,
    }


@pytest.mark.skipif(not os.path.exists("models/player_projection_model.pkl"), reason="player model artifact not present")
def test_predict_team_end_to_end_with_real_player_model(api, monkeypatch):
    artifact = api._load_pickle(api.PLAYER_MODEL_PATH)
    assert artifact is not None
    monkeypatch.setattr(api, "player_projection_artifact", artifact)
    monkeypatch.setattr(api, "LOAD_PLAYER_MODEL", True)
    with TestClient(api.app) as client:
        body = client.post("/predict/team", json=_first_game(api)).json()
    probs = body["probability_report"]["home_win_probability"]
    perf = body["projected_player_performance"]
    for side in ("home", "away"):
        block = perf[side]
        assert pm.invariant_violations(block) == []
        assert sum(1 for p in block["players"] if p["projected_minutes"] > 0) <= pm.ROTATION_SIZE
    margin = perf["home"]["totals"]["points"] - perf["away"]["totals"]["points"]
    assert margin * (probs - 0.5) >= 0
    assert body["projection_summary"]["margin_consistent_with_win_probability"] is True


def test_predict_team_response_flags_degraded(api, monkeypatch):
    """A block that fails its checks surfaces as projection_status=degraded on the response."""
    from tests.test_predict_team import _fake_player_artifact

    monkeypatch.setattr(api, "player_projection_artifact", _fake_player_artifact())
    real = pm.invariant_violations
    monkeypatch.setattr(pm, "invariant_violations", lambda block: ["points_vs_shooting"] if block.get("players") else [])
    with TestClient(api.app) as client:
        body = client.post("/predict/team", json=_first_game(api)).json()
    assert body["projection_status"] == "degraded"
    assert body["projected_player_performance"]["home"]["projection_status"] == "degraded"
    assert body["projected_player_performance"]["home"]["invariant_violations"] == ["points_vs_shooting"]
    monkeypatch.setattr(pm, "invariant_violations", real)
