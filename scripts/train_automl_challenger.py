"""AutoML challenger: pick the best of a few compact game models by walk-forward CV, then fit it the
same way as every other team model (train -> Platt calibration -> holdout; scripts/game_training.py)."""
import os
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

try:
    from xgboost import XGBClassifier
    HAS_XGB = True
except Exception:
    HAS_XGB = False

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from api.services.game_model import game_feature_columns  # noqa: E402
from scripts.game_training import load_game_rows, rolling_cv, time_split, train_and_register  # noqa: E402

MODEL_PATH = "models/automl_challenger.pkl"


def candidate_models():
    candidates = {
        "logreg_l2": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("model", LogisticRegression(max_iter=4000, C=0.1, random_state=42)),
        ]),
        "histgbdt": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("model", HistGradientBoostingClassifier(
                max_depth=3, learning_rate=0.04, max_iter=250, min_samples_leaf=40, l2_regularization=1.0,
                random_state=42,
            )),
        ]),
    }
    if HAS_XGB:
        candidates["xgb_compact"] = Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("model", XGBClassifier(
                n_estimators=200, max_depth=2, learning_rate=0.05, subsample=0.8, colsample_bytree=0.8,
                min_child_weight=20, reg_lambda=2.0, eval_metric="logloss", n_jobs=1, random_state=42,
            )),
        ])
    return candidates


def score_for_ranking(metric: dict) -> float:
    # Lower is better. Prioritize probabilistic quality.
    return float(metric["log_loss"]) + 0.6 * float(metric["brier_score"])


def run_automl_challenger(rows=None):
    rows = load_game_rows() if rows is None else rows
    split = time_split(rows)
    pre_test = pd.concat([split["train"], split["calibration"]])
    columns = game_feature_columns()
    leaderboard = []
    for name, estimator in candidate_models().items():
        folds = rolling_cv(estimator, columns, pre_test)
        if not folds:
            continue
        avg = {k: float(np.nanmean([f[k] for f in folds])) for k in ("accuracy", "roc_auc", "log_loss", "brier_score")}
        leaderboard.append({"model_name": name, "avg_metrics": avg, "score": score_for_ranking(avg)})
        print(f"[automl {name}] walk-forward log_loss={avg['log_loss']:.4f} brier={avg['brier_score']:.4f} auc={avg['roc_auc']:.4f}")
    if not leaderboard:
        raise RuntimeError("No valid AutoML challenger candidates were trainable.")
    leaderboard.sort(key=lambda item: item["score"])
    winner = leaderboard[0]["model_name"]
    print(f"AutoML winner: {winner}")
    return train_and_register(f"automl_{winner}", candidate_models()[winner], columns, MODEL_PATH,
                              "automl_challenger", rows=rows,
                              extra_metrics={"winner": winner, "leaderboard": leaderboard})


if __name__ == "__main__":
    run_automl_challenger()
