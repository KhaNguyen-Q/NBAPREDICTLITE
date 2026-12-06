"""
Fit a temperature scalar for models/xgb_tree_model.pkl on a held-out slice.

Writes models/tree_probability_calibration.json (tiny; safe to commit).
Improves Brier/logloss without changing hard accuracy/AUC much.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PROCESSED = ROOT / "data" / "processed" / "games_with_features.csv"
TREE_PATH = ROOT / "models" / "xgb_tree_model.pkl"
OUT_PATH = ROOT / "models" / "tree_probability_calibration.json"


def _apply_temperature(probs: np.ndarray, temperature: float) -> np.ndarray:
    eps = 1e-6
    p = np.clip(np.asarray(probs, dtype=float), eps, 1.0 - eps)
    logit = np.log(p / (1.0 - p))
    z = logit / float(temperature)
    return 1.0 / (1.0 + np.exp(-z))


def _nll(y: np.ndarray, p: np.ndarray) -> float:
    p = np.clip(p, 1e-6, 1.0 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def main():
    from scripts.model_utils import classification_metrics, time_aware_train_test_split

    if not TREE_PATH.exists() or not PROCESSED.exists():
        raise SystemExit("Missing tree model or processed features")

    df = pd.read_csv(PROCESSED)
    _, test_df, split_desc = time_aware_train_test_split(df, date_col="GAME_DATE", test_size=0.2)
    test_df = test_df.dropna(subset=["WIN"]).copy()
    tree = joblib.load(TREE_PATH)
    if isinstance(tree, dict) and tree.get("kind") == "game_win_probability":
        raise SystemExit("xgb_tree_model.pkl is a calibrated game model (see scripts/game_training.py); no temperature needed")
    feats = list(tree.feature_names_in_)
    X = test_df[feats].fillna(0)
    y = test_df["WIN"].astype(int).to_numpy()
    probs = tree.predict_proba(X)[:, 1]

    # Fit temperature on first half of holdout; report on second half.
    n = max(50, len(test_df) // 2)
    y_fit, y_eval = y[:n], y[n:]
    p_fit, p_eval = probs[:n], probs[n:]

    def objective(T: float) -> float:
        return _nll(y_fit, _apply_temperature(p_fit, T))

    res = minimize_scalar(objective, bounds=(0.2, 5.0), method="bounded")
    temperature = float(res.x)

    before = classification_metrics(y_eval, (p_eval >= 0.5).astype(int), p_eval)
    p_cal = _apply_temperature(p_eval, temperature)
    after = classification_metrics(y_eval, (p_cal >= 0.5).astype(int), p_cal)

    payload = {
        "model_name": "xgb_tree_model",
        "method": "temperature_scaling",
        "temperature": temperature,
        "fit_split": split_desc,
        "fit_rows": int(n),
        "eval_rows": int(len(y_eval)),
        "metrics_before": before,
        "metrics_after": after,
        "trained_at": datetime.now(timezone.utc).isoformat(),
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    print(json.dumps({"wrote": str(OUT_PATH), "temperature": temperature, "before": before, "after": after}, indent=2))


if __name__ == "__main__":
    main()
