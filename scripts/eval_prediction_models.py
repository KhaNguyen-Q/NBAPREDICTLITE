"""
Comparative offline eval for team win models + player projection smoke.

Writes reports/prediction_model_eval.json with Brier / logloss / accuracy / ROC-AUC
and player diversification metrics. Local data only; no network.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.model_utils import (  # noqa: E402
    classification_metrics,
    regression_metrics,
    time_aware_train_test_split,
)

PROCESSED = ROOT / "data" / "processed" / "games_with_features.csv"
PLAYER_LOGS = ROOT / "data" / "raw" / "player_game_logs_raw.csv"
OUT_PATH = ROOT / "reports" / "prediction_model_eval.json"
REGISTRY_DIR = ROOT / "models" / "registry"

TEAM_MODEL_PATHS = {
    "baseline": ROOT / "models" / "logistic_baseline.pkl",
    "tree": ROOT / "models" / "xgb_tree_model.pkl",
    "champion": ROOT / "models" / "champion_team_model.pkl",
    "ensemble": ROOT / "models" / "ensemble_meta.pkl",
    "automl_challenger": ROOT / "models" / "automl_challenger.pkl",
}
TREE_CALIBRATION_PATH = ROOT / "models" / "tree_probability_calibration.json"


def _load_tree_temperature():
    if not TREE_CALIBRATION_PATH.exists():
        return None
    try:
        payload = json.loads(TREE_CALIBRATION_PATH.read_text(encoding="utf-8"))
        t = float(payload.get("temperature") or 0)
        return t if t > 0 else None
    except Exception:
        return None


def _apply_temperature(probs: np.ndarray, temperature: float) -> np.ndarray:
    eps = 1e-6
    p = np.clip(np.asarray(probs, dtype=float), eps, 1.0 - eps)
    logit = np.log(p / (1.0 - p))
    z = logit / float(temperature)
    return 1.0 / (1.0 + np.exp(-z))


def _unwrap_estimator(artifact):
    if isinstance(artifact, dict):
        if artifact.get("model") is not None:
            return artifact["model"], list(artifact.get("feature_columns") or [])
        if artifact.get("meta_model") is not None:
            return artifact, list(artifact.get("baseline_features") or [])
    return artifact, []


def _feature_matrix(estimator, df: pd.DataFrame, feature_columns=None):
    names = None
    if feature_columns:
        names = list(feature_columns)
    elif hasattr(estimator, "feature_names_in_"):
        names = list(estimator.feature_names_in_)
    if not names:
        raise ValueError("No feature columns for estimator")
    missing = [c for c in names if c not in df.columns]
    if missing:
        raise ValueError(f"Missing columns: {missing[:8]}{'...' if len(missing) > 8 else ''}")
    return df[names].fillna(0), names


def _predict_proba_team(name: str, artifact, df: pd.DataFrame) -> np.ndarray:
    if name == "ensemble" or (isinstance(artifact, dict) and "meta_model" in artifact):
        meta = artifact if isinstance(artifact, dict) else None
        if meta is None:
            raise ValueError("ensemble artifact missing")
        base = meta["baseline_model"]
        tree = meta["tree_model"]
        meta_model = meta["meta_model"]
        Xb, _ = _feature_matrix(base, df, meta.get("baseline_features"))
        Xt, _ = _feature_matrix(tree, df, meta.get("tree_features"))
        bp = base.predict_proba(Xb)[:, 1]
        tp = tree.predict_proba(Xt)[:, 1]
        stacked = pd.DataFrame({"baseline_prob": bp, "tree_prob": tp})
        return meta_model.predict_proba(stacked)[:, 1]

    estimator, feats = _unwrap_estimator(artifact)
    X, _ = _feature_matrix(estimator, df, feats or None)
    return estimator.predict_proba(X)[:, 1]


def eval_team_models(test_size: float = 0.2):
    if not PROCESSED.exists():
        return {"status": "missing_data", "path": str(PROCESSED)}

    df = pd.read_csv(PROCESSED)
    if "WIN" not in df.columns:
        return {"status": "missing_label"}

    _, test_df, split_desc = time_aware_train_test_split(df, date_col="GAME_DATE", test_size=test_size)
    test_df = test_df.dropna(subset=["WIN"]).copy()
    y = test_df["WIN"].astype(int)
    results = {
        "status": "ok",
        "split": split_desc,
        "test_rows": int(len(test_df)),
        "positive_rate": float(y.mean()),
        "models": {},
    }

    for name, path in TEAM_MODEL_PATHS.items():
        entry = {"path": str(path.relative_to(ROOT)), "loadable": False}
        if not path.exists():
            entry["error"] = "missing_file"
            results["models"][name] = entry
            continue
        try:
            artifact = joblib.load(path)
            entry["loadable"] = True
            probs = np.asarray(_predict_proba_team(name, artifact, test_df), dtype=float)
            if name == "tree":
                temperature = _load_tree_temperature()
                if temperature is not None:
                    probs = _apply_temperature(probs, temperature)
                    entry["temperature"] = temperature
            preds = (probs >= 0.5).astype(int)
            metrics = classification_metrics(y, preds, probs)
            # Soft calibration diagnostics
            metrics["mean_predicted_prob"] = float(np.mean(probs))
            metrics["prob_std"] = float(np.std(probs))
            entry["metrics"] = metrics
            entry["artifact_type"] = type(artifact).__name__
            if isinstance(artifact, dict):
                entry["inner"] = type(artifact.get("model") or artifact.get("meta_model")).__name__
                if artifact.get("model_name"):
                    entry["model_name"] = artifact.get("model_name")
        except Exception as exc:
            entry["error"] = str(exc)
        results["models"][name] = entry

    # Rank by brier then log_loss
    ranked = []
    for name, entry in results["models"].items():
        m = entry.get("metrics") or {}
        if "brier_score" in m:
            ranked.append((name, m["brier_score"], m.get("log_loss"), m.get("accuracy"), m.get("roc_auc")))
    ranked.sort(key=lambda t: (t[1], t[2] if t[2] is not None else 9.0))
    results["rank_by_brier"] = [
        {"model": n, "brier_score": b, "log_loss": ll, "accuracy": a, "roc_auc": auc}
        for n, b, ll, a, auc in ranked
    ]
    return results


def eval_player_holdout_from_registry():
    """Prefer latest registry metrics; optionally verify artifact loads."""
    path = ROOT / "models" / "player_projection_model.pkl"
    out = {"path": str(path.relative_to(ROOT)), "loadable": False}
    if path.exists():
        try:
            art = joblib.load(path)
            out["loadable"] = True
            out["projection_version"] = art.get("projection_version") if isinstance(art, dict) else None
            out["has_minutes_model"] = bool(isinstance(art, dict) and art.get("minutes_model") is not None)
            out["has_rate_model"] = bool(isinstance(art, dict) and art.get("rate_model") is not None)
            unc = art.get("uncertainty") if isinstance(art, dict) else {}
            if unc:
                out["uncertainty"] = unc
        except Exception as exc:
            out["error"] = str(exc)

    # latest registry entry
    latest = ROOT / "models" / "registry" / "player_projection_model_20261126_023105.json"
    candidates = sorted(REGISTRY_DIR.glob("player_projection_model_*.json")) if REGISTRY_DIR.exists() else []
    if candidates:
        latest = candidates[-1]
    if latest.exists():
        with open(latest, "r", encoding="utf-8") as fh:
            reg = json.load(fh)
        out["registry_entry"] = str(latest.relative_to(ROOT))
        out["registry_metrics"] = reg.get("metrics", {})
        out["split"] = reg.get("split")
        out["test_rows"] = reg.get("test_rows")
    return out


def _side_stats(block):
    players = (block or {}).get("players") or []
    avail = [
        p for p in players
        if str(p.get("availability", "")).lower() not in {"out"}
        and float(p.get("availability_multiplier", 1.0) or 0.0) > 0.0
    ]
    mins = [float(p.get("projected_minutes", 0) or 0) for p in avail]
    pts = [float(p.get("projected_points", 0) or 0) for p in avail]
    sources = Counter(str(p.get("projection_source")) for p in avail)

    def nunique(vals):
        return len({round(float(v), 4) for v in vals})

    return {
        "n_available": len(avail),
        "nunique_min": nunique(mins),
        "nunique_pts": nunique(pts),
        "sum_min": round(sum(mins), 2),
        "max_pts": round(max(pts), 2) if pts else 0.0,
        "median_pts": round(sorted(pts)[len(pts) // 2], 2) if pts else 0.0,
        "sources": dict(sources),
        "status": (block or {}).get("projection_status"),
        "identical_min_pts": bool(len(avail) >= 8 and nunique(mins) <= 1 and nunique(pts) <= 1),
    }


def eval_serve_smoke(models=("baseline", "tree", "champion"), max_games=5):
    os.environ.setdefault("STRICT_STARTUP_CHECKS", "0")
    os.environ.setdefault("LOAD_PLAYER_MODEL", "1")
    import importlib
    import api.main as api_main

    importlib.reload(api_main)
    from api.main import TeamPredictionRequest, _load_upcoming_games_df, health, predict_team

    health_payload = health()
    games = _load_upcoming_games_df().sort_values("GAME_DATE").head(max_games)
    rows = []
    for _, g in games.iterrows():
        home = int(g["HOME_TEAM_ID"])
        away = int(g["AWAY_TEAM_ID"])
        gid = str(g["GAME_ID"])
        game_row = {"game_id": gid, "home_team_id": home, "away_team_id": away, "by_model": {}}
        for model in models:
            try:
                resp = predict_team(
                    TeamPredictionRequest(
                        home_team_id=home,
                        away_team_id=away,
                        game_id=gid,
                        model=model,
                        include_player_projection=True,
                        include_headlines=False,
                    )
                )
                home_block = (resp.get("projected_player_performance") or {}).get("home") or {}
                away_block = (resp.get("projected_player_performance") or {}).get("away") or {}
                prob = resp.get("probability_report") or {}
                game_row["by_model"][model] = {
                    "home_win_probability": prob.get("home_win_probability"),
                    "away_win_probability": prob.get("away_win_probability"),
                    "model": prob.get("model") or resp.get("model"),
                    "home_players": _side_stats(home_block),
                    "away_players": _side_stats(away_block),
                }
            except Exception as exc:
                game_row["by_model"][model] = {"error": str(exc)}
        rows.append(game_row)

    identical_flags = 0
    sides = 0
    for row in rows:
        sample = row["by_model"].get("champion") or row["by_model"].get("baseline") or {}
        for side in ("home_players", "away_players"):
            s = sample.get(side) or {}
            if s.get("n_available", 0) >= 8:
                sides += 1
                if s.get("identical_min_pts"):
                    identical_flags += 1

    return {
        "health": {
            "models_loaded": health_payload.get("models_loaded"),
            "player_projection_model_loaded": health_payload.get("player_projection_model_loaded"),
            "serve_profile": health_payload.get("serve_profile"),
            "load_player_model": health_payload.get("load_player_model"),
        },
        "games_evaluated": len(rows),
        "identical_min_pts_sides": identical_flags,
        "sides_checked": sides,
        "games": rows,
    }


def inventory():
    items = []
    for name, path in list(TEAM_MODEL_PATHS.items()) + [
        ("player_projection", ROOT / "models" / "player_projection_model.pkl"),
        ("lstm", ROOT / "models" / "lstm_sequence_model.pt"),
    ]:
        items.append({
            "name": name,
            "path": str(path.relative_to(ROOT)),
            "exists": path.exists(),
            "size_bytes": path.stat().st_size if path.exists() else 0,
        })
    api_keys = ["baseline", "tree", "champion"]
    return {
        "artifacts": items,
        "api_resolve_model_keys": api_keys,
        "api_default_model_note": "API DEFAULT_TEAM_MODEL prefers champion when loaded (override via DEFAULT_TEAM_MODEL env); frontend defaultModel() returns champion",
        "tree_temperature": _load_tree_temperature(),
        "offline_only": ["ensemble", "automl_challenger", "lstm"],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-serve-smoke", action="store_true")
    parser.add_argument("--max-games", type=int, default=5)
    parser.add_argument("--out", type=str, default=str(OUT_PATH))
    args = parser.parse_args()

    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "inventory": inventory(),
        "team_holdout": eval_team_models(),
        "player_registry": eval_player_holdout_from_registry(),
    }
    if not args.skip_serve_smoke:
        try:
            payload["serve_smoke"] = eval_serve_smoke(max_games=args.max_games)
        except Exception as exc:
            payload["serve_smoke"] = {"error": str(exc)}

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    print(json.dumps({
        "wrote": str(out),
        "rank_by_brier": (payload.get("team_holdout") or {}).get("rank_by_brier"),
        "serve_identical_sides": (payload.get("serve_smoke") or {}).get("identical_min_pts_sides"),
    }, indent=2))


if __name__ == "__main__":
    main()
