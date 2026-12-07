"""Shared training for the game-level home-win models (baseline, tree, AutoML challenger).

Split (time-ordered, never shuffled):
  * test        = games on/after MODEL_HOLDOUT_START (default: latest game - MODEL_HOLDOUT_DAYS, 270 days),
  * calibration = the last MODEL_CALIBRATION_FRACTION (15%) of game dates before the test window,
  * train       = everything earlier.
The model is fit on train, Platt-calibrated on calibration, and scored once on test. The served
artifact is exactly that model, so the reported metrics describe what production serves. Every model
in a run uses the same split, so the promotion gate compares like with like (see model_promotion.py).

Preseason (SEASON_ID 1xxxx) and All-Star (3xxxx) games are left out: rotations are not real.
SEASON_ID is read only for that filter and is never a feature.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from copy import deepcopy
from datetime import datetime, timezone
from typing import Dict, List, Optional

import joblib
import numpy as np
import pandas as pd

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from api.services import game_model  # noqa: E402
from scripts.model_utils import (  # noqa: E402
    classification_metrics,
    rolling_time_splits,
    write_calibration_report,
    write_registry_entry,
)

PROCESSED_PATH = "data/processed/games_with_features.csv"
HOLDOUT_DAYS = int(os.environ.get("MODEL_HOLDOUT_DAYS", "270"))
HOLDOUT_START = os.environ.get("MODEL_HOLDOUT_START", "").strip() or None
CALIBRATION_FRACTION = float(os.environ.get("MODEL_CALIBRATION_FRACTION", "0.15"))
CALIBRATION_METHOD = os.environ.get("MODEL_CALIBRATION_METHOD", "platt").strip().lower()
MODEL_SEASON_TYPES = {2, 4, 5, 6}  # regular season, playoffs, play-in, NBA Cup final


def load_game_rows(path: str = PROCESSED_PATH) -> pd.DataFrame:
    if not os.path.exists(path):
        raise FileNotFoundError(f"Processed dataset not found: {path}")
    processed = pd.read_csv(path)
    if processed.empty or "WIN" not in processed.columns:
        raise ValueError("Processed dataset is empty or has no WIN label.")
    rows = game_model.build_game_rows(processed)
    season_type = (rows["SEASON_ID"].fillna(0).astype(int) // 10000)
    rows = rows[season_type.isin(MODEL_SEASON_TYPES)].reset_index(drop=True)
    if rows["HOME_WIN"].nunique() < 2:
        raise ValueError("HOME_WIN must contain both classes for training.")
    return rows


def time_split(rows: pd.DataFrame, holdout_start: Optional[str] = None, holdout_days: int = HOLDOUT_DAYS,
               calibration_fraction: float = CALIBRATION_FRACTION) -> dict:
    dates = pd.to_datetime(rows["GAME_DATE"])
    start = pd.Timestamp(holdout_start or HOLDOUT_START) if (holdout_start or HOLDOUT_START) else dates.max() - pd.Timedelta(days=holdout_days)
    pre_dates = np.sort(dates[dates < start].unique())
    if len(pre_dates) < 50 or (dates >= start).sum() < 50:
        raise ValueError(f"Not enough games around holdout start {start.date()}")
    cal_start = pd.Timestamp(pre_dates[int(len(pre_dates) * (1 - calibration_fraction))])
    train = rows[dates < cal_start]
    cal = rows[(dates >= cal_start) & (dates < start)]
    test = rows[dates >= start]
    signature = {
        "train": [str(train["GAME_DATE"].min().date()), str(train["GAME_DATE"].max().date()), int(len(train))],
        "calibration": [str(cal["GAME_DATE"].min().date()), str(cal["GAME_DATE"].max().date()), int(len(cal))],
        "test": [str(test["GAME_DATE"].min().date()), str(test["GAME_DATE"].max().date()), int(len(test))],
    }
    signature["id"] = hashlib.sha1(json.dumps(signature, sort_keys=True).encode()).hexdigest()[:12]
    return {"train": train, "calibration": cal, "test": test, "signature": signature}


def _metrics(y, p) -> Dict[str, float]:
    p = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    return classification_metrics(y, (p >= 0.5).astype(int), p)


def rolling_cv(estimator, columns: List[str], pre_test: pd.DataFrame, n_splits: int = 4) -> List[dict]:
    """Uncalibrated walk-forward folds inside the pre-test window (stability signal for the score)."""
    data = pre_test.reset_index(drop=True)
    results = []
    for train_idx, test_idx, label in rolling_time_splits(data, date_col="GAME_DATE", n_splits=n_splits, min_train_dates=200):
        y_tr, y_te = data.loc[train_idx, "HOME_WIN"], data.loc[test_idx, "HOME_WIN"]
        if y_tr.nunique() < 2 or y_te.nunique() < 2:
            continue
        est = deepcopy(estimator).fit(data.loc[train_idx, columns], y_tr)
        m = _metrics(y_te, est.predict_proba(data.loc[test_idx, columns])[:, 1])
        m["fold"] = label
        results.append(m)
    return results


def home_rate_reference(split: dict) -> Dict[str, float]:
    """Metrics of always predicting the training home-win rate: the floor any model must clear."""
    rate = float(split["train"]["HOME_WIN"].mean())
    y = split["test"]["HOME_WIN"]
    return {**_metrics(y, np.full(len(y), rate)), "home_win_rate": rate}


def holdout_by_season(test: pd.DataFrame, p_test) -> Dict[str, dict]:
    """Holdout metrics per season ("2025-26", "2026-27") so this season can be read on its own."""
    p = pd.Series(np.asarray(p_test, dtype=float), index=test.index)
    out = {}
    start_year = (test["SEASON_ID"].fillna(0).astype(int) % 10000)
    for year, idx in test.groupby(start_year).groups.items():
        y = test.loc[idx, "HOME_WIN"]
        if len(y) >= 20 and y.nunique() == 2:
            out[f"{int(year)}-{str(int(year) + 1)[-2:]}"] = {**_metrics(y, p.loc[idx]), "games": int(len(y))}
    return out


def fit_game_model(model_name: str, estimator, columns: List[str], split: dict,
                   calibration_method: str = CALIBRATION_METHOD) -> dict:
    columns = game_model.assert_leak_free(columns, context=model_name)
    train, cal, test = split["train"], split["calibration"], split["test"]
    est = deepcopy(estimator).fit(train[columns], train["HOME_WIN"])
    artifact = {
        "kind": game_model.ARTIFACT_KIND,
        "version": game_model.ARTIFACT_VERSION,
        "model_name": model_name,
        "model": est,
        "feature_columns": list(columns),
        "feature_medians": {c: float(v) for c, v in train[columns].median().fillna(0.0).items()},
        "leak_free": True,
        "split": split["signature"],
    }
    raw_cal = game_model.raw_probability(artifact, cal)
    fit = game_model.fit_isotonic if calibration_method == "isotonic" else game_model.fit_platt
    artifact["calibration"] = fit(raw_cal, cal["HOME_WIN"])
    raw_test = game_model.raw_probability(artifact, test)
    p_test = game_model.predict_home_win(artifact, test)
    artifact["metrics"] = {
        "holdout": _metrics(test["HOME_WIN"], p_test),
        "holdout_uncalibrated": _metrics(test["HOME_WIN"], raw_test),
        "calibration_window": _metrics(cal["HOME_WIN"], game_model.predict_home_win(artifact, cal)),
        "home_rate_reference": home_rate_reference(split),
        "holdout_by_season": holdout_by_season(test, p_test),
    }
    artifact["uncertainty"] = game_model.fit_uncertainty(
        artifact, raw_cal, cal["HOME_WIN"], train[columns], test["HOME_WIN"].to_numpy(), p_test,
    )
    artifact["trained_at"] = datetime.now(timezone.utc).isoformat()
    return artifact


def save_and_register(artifact: dict, model_path: str, registry_name: str, rolling: List[dict],
                      calibration_report: dict, extra_metrics: Optional[dict] = None) -> str:
    os.makedirs(os.path.dirname(model_path), exist_ok=True)
    joblib.dump(artifact, model_path, compress=3)
    metrics = {**artifact["metrics"], "rolling_cv": rolling,
               "calibration": {k: calibration_report.get(k) for k in ("ece", "bins", "path")}}
    if extra_metrics:
        metrics.update(extra_metrics)
    split = artifact["split"]
    return write_registry_entry(
        model_name=registry_name, model_path=model_path, task_type="game_home_win_probability",
        dataset_path=PROCESSED_PATH, feature_columns=artifact["feature_columns"], metrics=metrics,
        split_description=f"time split {split['id']}: train {split['train']}, calibration {split['calibration']}, test {split['test']}",
        extra={"kind": artifact["kind"], "leak_free": True, "split_id": split["id"], "split": split,
               "calibration_method": artifact["calibration"]["method"], "trained_at": artifact["trained_at"],
               "train_rows": split["train"][2], "test_rows": split["test"][2]},
    )


def train_and_register(model_name: str, estimator, columns: List[str], model_path: str, registry_name: str,
                       rows: Optional[pd.DataFrame] = None, extra_metrics: Optional[dict] = None) -> dict:
    rows = load_game_rows() if rows is None else rows
    split = time_split(rows)
    artifact = fit_game_model(model_name, estimator, columns, split)
    p_test = game_model.predict_home_win(artifact, split["test"])
    report = write_calibration_report(registry_name, split["test"]["HOME_WIN"].to_numpy(), p_test, out_dir="reports", n_bins=10)
    rolling = rolling_cv(estimator, artifact["feature_columns"], pd.concat([split["train"], split["calibration"]]))
    registry_path = save_and_register(artifact, model_path, registry_name, rolling, report, extra_metrics)
    m = artifact["metrics"]["holdout"]
    print(f"[{registry_name}] holdout {split['signature']['test']}: log_loss={m['log_loss']:.4f} "
          f"brier={m['brier_score']:.4f} acc={m['accuracy']:.4f} auc={m['roc_auc']:.4f} ece={report['ece']:.4f} "
          f"({len(artifact['feature_columns'])} features, {artifact['calibration']['method']} calibration)")
    print(f"[{registry_name}] registry entry {registry_path}")
    return {**artifact, "registry_entry_path": registry_path, "rolling_cv": rolling, "ece": report["ece"]}
