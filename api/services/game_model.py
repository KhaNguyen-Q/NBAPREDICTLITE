"""One home-win probability per game, from leak-free pre-game features.

Training (scripts/game_training.py) and serving (api/main.py) both build features here, so the
columns a model was fit on are exactly the columns it is served.

A game row is the home team's point of view:
  * form features become home-minus-away differences (``pts_last10_diff``),
  * schedule features stay per side (``home_rest_days``, ``away_rest_days``),
  * home court is the model intercept: every row is a home row, so there is no home-flag column.

Only columns in ``FORM_FEATURES`` / ``SCHEDULE_FEATURES`` can become features. ``assert_leak_free``
rejects anything else, and anything that looks like an id, a date, a location, or a same-game box
score stat, so GAME_ID / SEASON_ID / TEAM_ID can never reach a model again.

Artifacts are plain dicts of sklearn / xgboost objects (no repo classes), so they unpickle anywhere:

    {"kind": "game_win_probability", "version": 1, "model": <estimator>, "feature_columns": [...],
     "calibration": {"method": "platt", "coef": a, "intercept": b}, "feature_medians": {...}, ...}
"""
from __future__ import annotations

import logging
import re
from typing import Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

LOGGER = logging.getLogger("court_line.game_model")

ARTIFACT_KIND = "game_win_probability"
ARTIFACT_VERSION = 1

# Per-team rolling form, all computed from games *before* this one (shift(1) in build_features).
FORM_FEATURES = [
    "pts_last5", "pts_last10",
    "reb_last5", "reb_last10",
    "ast_last5", "ast_last10",
    "fg_pct_last5", "fg_pct_last10",
    "fg3_pct_last5", "fg3_pct_last10",
    "ft_pct_last5", "ft_pct_last10",
    "plus_minus_last5", "plus_minus_last10",
    "WIN_STREAK",
]
# Per-side schedule context, known before tip-off.
SCHEDULE_FEATURES = ["REST_DAYS", "BACK_TO_BACK", "TRAVEL_DISTANCE", "TIMEZONE_SHIFT", "fatigue_index"]
# Small, stable set for the logistic baseline every other model is judged against.
BASELINE_FORM = ["pts_last10", "reb_last10", "ast_last10", "plus_minus_last10"]
BASELINE_SCHEDULE = ["REST_DAYS", "BACK_TO_BACK"]

# Never features, whatever the allowlist says. INJURY_IMPACT is out because the history is almost all
# zeros while serving uses live injury reports (train/serve skew); ADULT_ENTERTAINMENT_INDEX is a
# constant per venue city, i.e. a home-team identifier.
DENYLIST = {
    "GAME_ID", "SEASON_ID", "TEAM_ID", "PLAYER_ID", "HOME_TEAM_ID", "AWAY_TEAM_ID", "HOME_TEAM", "AWAY_TEAM",
    "OPPONENT", "TEAM_ABBREVIATION", "TEAM_NAME", "MATCHUP", "GAME_DATE", "PREV_GAME_DATE",
    "WIN", "WL", "HOME_WIN", "MIN", "PTS", "REB", "AST", "FGM", "FGA", "FG_PCT", "FG3M", "FG3A", "FG3_PCT",
    "FTM", "FTA", "FT_PCT", "OREB", "DREB", "STL", "BLK", "TOV", "PF", "PLUS_MINUS",
    "INJURY_IMPACT", "ADULT_ENTERTAINMENT_INDEX", "OPPONENT_ADULT_QUALITY",
    "CURRENT_LAT", "CURRENT_LON", "PREV_LAT", "PREV_LON", "TRAVEL_KM", "TZ_DIFF",
    "HOME", "IS_AWAY",
}
_LEAKY_PATTERN = re.compile(r"(^|_)(ID|IDS|DATE|DATES|ORDINAL|SEASON|LAT|LON|TIMESTAMP|YEAR)($|_)", re.IGNORECASE)


class LeakageError(ValueError):
    """A model would see an identifier, a date, or a same-game statistic."""


def _side_feature(prefix: str, feature: str) -> str:
    return f"{prefix}_{feature.lower()}"


def form_diff_name(feature: str) -> str:
    return f"{feature.lower()}_diff"


def game_feature_columns(form: Iterable[str] = FORM_FEATURES, schedule: Iterable[str] = SCHEDULE_FEATURES) -> List[str]:
    columns = [form_diff_name(f) for f in form]
    for feature in schedule:
        columns += [_side_feature("home", feature), _side_feature("away", feature)]
    return columns


ALLOWED_COLUMNS = frozenset(game_feature_columns())
BASELINE_COLUMNS = game_feature_columns(BASELINE_FORM, BASELINE_SCHEDULE)


def _base_name(column: str) -> str:
    name = str(column)
    for prefix in ("home_", "away_"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    if name.endswith("_diff"):
        name = name[: -len("_diff")]
    return name


def leakage_problems(columns: Iterable[str]) -> List[str]:
    """Why each offending column is not allowed; empty when the set is leak-free."""
    problems = []
    for column in columns:
        base = _base_name(column)
        if str(column).upper() in DENYLIST or base.upper() in DENYLIST:
            problems.append(f"{column}: denylisted (identifier or same-game statistic)")
        elif _LEAKY_PATTERN.search(str(column)):
            problems.append(f"{column}: looks like an id, date, season, or location")
        elif column not in ALLOWED_COLUMNS:
            problems.append(f"{column}: not in the game-model feature allowlist")
    return problems


def assert_leak_free(columns: Iterable[str], context: str = "model") -> List[str]:
    columns = list(columns)
    problems = leakage_problems(columns)
    if problems:
        raise LeakageError(f"{context} has leaky features: " + "; ".join(problems))
    return columns


# --- feature construction ------------------------------------------------------------------------

def _num(frame: pd.DataFrame, column: str) -> pd.Series:
    if column not in frame.columns:
        return pd.Series(0.0, index=frame.index)
    return pd.to_numeric(frame[column], errors="coerce").astype(float)


def game_features_frame(home: pd.DataFrame, away: pd.DataFrame, columns: Optional[List[str]] = None) -> pd.DataFrame:
    """Game features from aligned home / away team rows (same index). Missing inputs become NaN."""
    away = away.set_index(home.index)
    out = pd.DataFrame(index=home.index)
    for feature in FORM_FEATURES:
        out[form_diff_name(feature)] = _num(home, feature) - _num(away, feature)
    for feature in SCHEDULE_FEATURES:
        out[_side_feature("home", feature)] = _num(home, feature)
        out[_side_feature("away", feature)] = _num(away, feature)
    return out[columns] if columns is not None else out


def game_features_from_rows(home_row, away_row, columns: Optional[List[str]] = None) -> Dict[str, float]:
    """Serving: one game's features from the two inference rows."""
    frame = game_features_frame(pd.DataFrame([dict(home_row)]), pd.DataFrame([dict(away_row)]), columns)
    return {k: float(v) for k, v in frame.iloc[0].items()}


def build_game_rows(processed: pd.DataFrame) -> pd.DataFrame:
    """Pair games_with_features.csv team rows into one home-perspective row per game.

    GAME_ID is used here only to pair the two rows of a game; it is never a feature.
    Games without exactly one home and one away row (neutral-site oddities, partial data) are dropped.
    """
    df = processed.copy()
    df["GAME_DATE"] = pd.to_datetime(df["GAME_DATE"], errors="coerce")
    df = df.dropna(subset=["GAME_DATE", "GAME_ID", "TEAM_ID"])
    df["_GAME_KEY"] = df["GAME_ID"].astype(str) + "|" + df["GAME_DATE"].dt.strftime("%Y-%m-%d")
    home_flag = _num(df, "HOME").fillna(0).astype(int)
    counts = df.assign(_H=home_flag).groupby("_GAME_KEY")["_H"].agg(["size", "sum"])
    valid = counts[(counts["size"] == 2) & (counts["sum"] == 1)].index
    df = df[df["_GAME_KEY"].isin(valid)]
    home = df[_num(df, "HOME").fillna(0) == 1].set_index("_GAME_KEY").sort_index()
    away = df[_num(df, "HOME").fillna(0) == 0].set_index("_GAME_KEY").sort_index()
    away = away.loc[home.index]
    rows = game_features_frame(home, away)
    rows.insert(0, "GAME_DATE", home["GAME_DATE"])
    rows.insert(1, "GAME_ID", home["GAME_ID"].astype(str))
    rows.insert(2, "SEASON_ID", _num(home, "SEASON_ID"))
    rows.insert(3, "HOME_TEAM_ID", home["TEAM_ID"].astype(int))
    rows.insert(4, "AWAY_TEAM_ID", away["TEAM_ID"].astype(int))
    rows["HOME_WIN"] = _num(home, "WIN")
    rows = rows.dropna(subset=["HOME_WIN"]).sort_values(["GAME_DATE", "GAME_ID"]).reset_index(drop=True)
    rows["HOME_WIN"] = rows["HOME_WIN"].astype(int)
    return rows


# --- artifacts -------------------------------------------------------------------------------------

def is_game_model(artifact) -> bool:
    return isinstance(artifact, dict) and artifact.get("kind") == ARTIFACT_KIND


def _logit(p):
    p = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def apply_calibration(calibration: Optional[dict], raw) -> np.ndarray:
    raw = np.asarray(raw, dtype=float)
    if not calibration:
        return raw
    method = calibration.get("method")
    if method == "platt":
        z = float(calibration["coef"]) * _logit(raw) + float(calibration["intercept"])
        return 1.0 / (1.0 + np.exp(-z))
    if method == "isotonic":
        return np.clip(calibration["model"].predict(raw), 1e-4, 1 - 1e-4)
    return raw


def fit_platt(raw, y) -> dict:
    from sklearn.linear_model import LogisticRegression

    lr = LogisticRegression(C=1e6, max_iter=1000)
    lr.fit(_logit(raw).reshape(-1, 1), np.asarray(y, dtype=int))
    return {"method": "platt", "coef": float(lr.coef_[0][0]), "intercept": float(lr.intercept_[0])}


def fit_isotonic(raw, y) -> dict:
    from sklearn.isotonic import IsotonicRegression

    iso = IsotonicRegression(out_of_bounds="clip", y_min=1e-4, y_max=1 - 1e-4)
    iso.fit(np.asarray(raw, dtype=float), np.asarray(y, dtype=int))
    return {"method": "isotonic", "model": iso}


def raw_probability(artifact: dict, features: pd.DataFrame) -> np.ndarray:
    columns = artifact["feature_columns"]
    X = features.reindex(columns=columns).astype(float)
    medians = artifact.get("feature_medians") or {}
    X = X.fillna(pd.Series(medians, dtype=float)).fillna(0.0)
    return artifact["model"].predict_proba(X)[:, 1]


def predict_home_win(artifact: dict, features: pd.DataFrame) -> np.ndarray:
    """Calibrated P(home win) for each row."""
    return apply_calibration(artifact.get("calibration"), raw_probability(artifact, features))


# --- per-game uncertainty ---------------------------------------------------------------------------
#
# The interval is for the win probability itself, built in logit space from four independent pieces:
#   platt        - uncertainty of the two calibration coefficients at this game's raw score (larger for
#                  games the calibration window saw few examples of, i.e. extreme scores);
#   parameter    - logistic models only: the Laplace (Fisher) covariance of the fitted coefficients at this
#                  game's standardized features (larger for unusual feature combinations);
#   calibration  - the holdout's calibration residual (RMS of observed minus predicted across probability
#                  bins), converted to the logit scale at this game's probability;
#   disagreement - spread of the logits of the other distinct models on this game.
# Nothing here is a constant: every piece depends on the game's features or probability.

DEFAULT_CALIBRATION_RMSE = 0.05  # used only for artifacts trained before this block existed
_FALLBACK_RAW_LOGIT_STD = 0.6


def _binned_calibration_rmse(y, p, bins: int = 8) -> float:
    y, p = np.asarray(y, dtype=float), np.asarray(p, dtype=float)
    if len(y) < bins * 10:
        bins = max(2, len(y) // 10)
    order = np.argsort(p)
    total, weight = 0.0, 0
    for chunk in np.array_split(order, bins):
        if len(chunk) == 0:
            continue
        total += len(chunk) * (float(y[chunk].mean()) - float(p[chunk].mean())) ** 2
        weight += len(chunk)
    return float(np.sqrt(total / weight)) if weight else DEFAULT_CALIBRATION_RMSE


def _design_with_intercept(artifact: dict, features: pd.DataFrame) -> Optional[np.ndarray]:
    """Standardized features + a column of ones, for logistic pipelines (imputer/scaler + LogisticRegression)."""
    model = artifact.get("model")
    steps = getattr(model, "named_steps", None)
    if not steps or not hasattr(list(steps.values())[-1], "coef_"):
        return None
    columns = artifact["feature_columns"]
    X = features.reindex(columns=columns).astype(float)
    X = X.fillna(pd.Series(artifact.get("feature_medians") or {}, dtype=float)).fillna(0.0)
    Z = np.asarray(model[:-1].transform(X), dtype=float) if len(steps) > 1 else X.to_numpy()
    return np.hstack([Z, np.ones((len(Z), 1))])


def fit_uncertainty(artifact: dict, cal_raw, y_cal, train_features: pd.DataFrame, y_holdout, p_holdout) -> dict:
    """Small, picklable summary stored in the artifact at training time (see ``probability_interval``)."""
    out: dict = {"calibration_rmse": _binned_calibration_rmse(y_holdout, p_holdout), "calibration_rows": int(len(y_cal))}
    cal = artifact.get("calibration") or {}
    if cal.get("method") == "platt":
        l = _logit(cal_raw)
        D = np.column_stack([l, np.ones_like(l)])
        p = 1.0 / (1.0 + np.exp(-(cal["coef"] * l + cal["intercept"])))
        H = (D * (p * (1 - p))[:, None]).T @ D
        out["platt_cov"] = np.linalg.pinv(H).tolist()
    D = _design_with_intercept(artifact, train_features)
    if D is not None:
        est = list(artifact["model"].named_steps.values())[-1]
        p = est.predict_proba(artifact["model"][:-1].transform(
            train_features.reindex(columns=artifact["feature_columns"]).astype(float)
            .fillna(pd.Series(artifact.get("feature_medians") or {}, dtype=float)).fillna(0.0)))[:, 1]
        H = (D * (p * (1 - p))[:, None]).T @ D
        penalty = np.eye(D.shape[1]) / float(getattr(est, "C", 1.0))
        penalty[-1, -1] = 0.0
        out["param_cov"] = np.linalg.pinv(H + penalty).tolist()
    return out


def uncertainty_components(artifact: dict, features: pd.DataFrame, home_prob: float, other_logits: Iterable[float] = ()) -> Dict[str, float]:
    """Standard errors, in logit units, of each piece for the first row of ``features``."""
    u = artifact.get("uncertainty") or {}
    raw = float(_logit(raw_probability(artifact, features))[0])
    calibration = artifact.get("calibration") or {}
    comp: Dict[str, float] = {}
    if u.get("platt_cov") is not None:
        v = np.array([raw, 1.0])
        comp["platt"] = float(np.sqrt(max(0.0, v @ np.asarray(u["platt_cov"]) @ v)))
    elif calibration.get("method") == "platt":
        n = int(u.get("calibration_rows") or ((artifact.get("split") or {}).get("calibration") or [0, 0, 0])[2] or 500)
        comp["platt"] = float(np.sqrt((1.0 + (raw / _FALLBACK_RAW_LOGIT_STD) ** 2) / (n * 0.24)))
    else:
        comp["platt"] = 0.0
    D = _design_with_intercept(artifact, features) if u.get("param_cov") is not None else None
    if D is not None:
        slope = float(calibration.get("coef", 1.0)) if calibration.get("method") == "platt" else 1.0
        comp["parameter"] = float(abs(slope) * np.sqrt(max(0.0, D[0] @ np.asarray(u["param_cov"]) @ D[0])))
    else:
        comp["parameter"] = 0.0
    p = float(np.clip(home_prob, 0.02, 0.98))
    rmse = float(u.get("calibration_rmse", DEFAULT_CALIBRATION_RMSE))
    comp["calibration"] = rmse / (p * (1.0 - p))
    others = [float(x) for x in other_logits]
    comp["disagreement"] = float(np.std(others + [float(_logit(home_prob))])) if others else 0.0
    return comp


def probability_interval(artifact: dict, features: pd.DataFrame, home_prob: float, other_probs: Iterable[float] = (),
                         z: float = 1.2816) -> dict:
    """Per-game interval for P(home win): ``logit(p) +/- z * sqrt(sum of the component variances)``."""
    comp = uncertainty_components(artifact, features, home_prob, [float(_logit(q)) for q in other_probs])
    se = float(np.sqrt(sum(v * v for v in comp.values())))
    centre = float(_logit(home_prob))
    low = float(1.0 / (1.0 + np.exp(-(centre - z * se))))
    high = float(1.0 / (1.0 + np.exp(-(centre + z * se))))
    return {"low": low, "high": high, "logit_se": se, "components": {k: round(v, 4) for k, v in comp.items()}}


def explain(artifact: dict, features: Dict[str, float], top_n: int = 10) -> dict:
    """Per-feature contributions to the home team's logit (positive = favors the home team).

    Linear models: exact coefficient * standardized value. XGBoost: TreeSHAP. Anything else:
    the logit change when the feature is replaced by its training median.
    """
    columns = artifact["feature_columns"]
    X = pd.DataFrame([features]).reindex(columns=columns).astype(float)
    X = X.fillna(pd.Series(artifact.get("feature_medians") or {}, dtype=float)).fillna(0.0)
    model = artifact["model"]
    steps = getattr(model, "named_steps", {}) or {}
    final = steps.get("model") or steps.get("logreg") or (list(steps.values())[-1] if steps else model)
    method, base, contrib = "median_substitution", None, {}
    try:
        if hasattr(final, "coef_") and "scaler" in steps:
            pre = model[:-1].transform(X)
            values = np.asarray(pre)[0] * np.asarray(final.coef_)[0]
            contrib = dict(zip(columns, values.tolist()))
            base, method = float(np.asarray(final.intercept_)[0]), "linear_contributions"
        elif hasattr(final, "get_booster"):
            import xgboost as xgb

            pre = model[:-1].transform(X) if steps and len(steps) > 1 else X.to_numpy()
            dm = xgb.DMatrix(np.asarray(pre, dtype=float), feature_names=columns)
            shap = final.get_booster().predict(dm, pred_contribs=True)[0]
            contrib = dict(zip(columns, shap[:-1].tolist()))
            base, method = float(shap[-1]), "tree_shap_pred_contribs"
    except Exception as exc:  # fall through to the model-agnostic path
        LOGGER.warning("explanation fallback for %s: %s", artifact.get("model_name"), exc)
        contrib = {}
    if not contrib:
        full = float(_logit(model.predict_proba(X)[:, 1])[0])
        medians = artifact.get("feature_medians") or {}
        for column in columns:
            swapped = X.copy()
            swapped[column] = float(medians.get(column, 0.0))
            contrib[column] = full - float(_logit(model.predict_proba(swapped)[:, 1])[0])
    total = sum(abs(v) for v in contrib.values()) or 1.0
    ranked = sorted(contrib.items(), key=lambda kv: abs(kv[1]), reverse=True)[:top_n]
    probability = float(predict_home_win(artifact, X)[0])
    return {
        "available": True,
        "method": method,
        "base_value": round(base, 6) if base is not None else None,
        "probability_from_explanation": round(probability, 6),
        "top_features": [
            {"feature": k, "contribution": round(float(v), 6), "impact_pct": round(abs(v) / total * 100.0, 2),
             "direction": "up" if v >= 0 else "down"}
            for k, v in ranked
        ],
    }


def mirror_explanation(block: dict) -> dict:
    """The away team's view of a game explanation: same features, opposite direction."""
    if not block.get("available"):
        return dict(block)
    out = dict(block)
    p = block.get("probability_from_explanation")
    out["probability_from_explanation"] = round(1.0 - float(p), 6) if p is not None else None
    out["top_features"] = [
        {**row, "contribution": -float(row["contribution"]), "direction": "down" if row["direction"] == "up" else "up"}
        for row in block.get("top_features", [])
    ]
    return out
