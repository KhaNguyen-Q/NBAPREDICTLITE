"""Pick the team champion from this run's game models.

Rules:
  * Only leak-free game models (kind=game_win_probability) trained on the same time split as the
    logistic baseline are eligible, so every score comes from the same holdout games.
  * The champion is the lowest score; a challenger must beat the baseline by PROMOTION_MIN_IMPROVEMENT,
    otherwise the simpler baseline is the champion.
  * The previous champion is recorded but not compared: it may be a team-row model trained with
    GAME_ID / SEASON_ID, and older holdouts are different games anyway.
"""
import json
import os
import shutil

import joblib

REGISTRY_INDEX_PATH = "models/registry/index.json"
CHAMPION_MODEL_PATH = "models/champion_team_model.pkl"
CHAMPION_META_PATH = "models/champion_team_model_meta.json"
PROMOTION_MIN_IMPROVEMENT = float(os.environ.get("PROMOTION_MIN_IMPROVEMENT", "0.005"))
BASELINE_NAME = "logistic_baseline"
SUPPORTED = {"logistic_baseline", "xgb_tree_model", "automl_challenger"}
GAME_MODEL_KIND = "game_win_probability"


def _load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _model_score(entry_payload):
    metrics = entry_payload.get("metrics", {})
    holdout = metrics.get("holdout") or metrics.get("winner_holdout") or {}
    rolling = metrics.get("rolling_cv") or []
    log_loss = float(holdout.get("log_loss", 9.0))
    brier = float(holdout.get("brier_score", 9.0))
    if rolling:
        try:
            roll_log = sum(float(r.get("log_loss", 0.0)) for r in rolling) / len(rolling)
            roll_brier = sum(float(r.get("brier_score", 0.0)) for r in rolling) / len(rolling)
        except Exception:
            roll_log, roll_brier = log_loss, brier
    else:
        roll_log, roll_brier = log_loss, brier
    # Lower is better. Heavier weight on calibrated probabilistic quality.
    return 0.45 * log_loss + 0.30 * brier + 0.15 * roll_log + 0.10 * roll_brier


def _artifact_is_leak_free_game_model(model_path):
    try:
        artifact = joblib.load(model_path)
    except Exception:
        return False
    if not (isinstance(artifact, dict) and artifact.get("kind") == GAME_MODEL_KIND):
        return False
    from api.services.game_model import leakage_problems

    return not leakage_problems(artifact.get("feature_columns") or [])


def eligible_candidates(entries):
    """Latest registry entry per supported model that is a leak-free game model."""
    seen, out = set(), []
    for item in entries:
        name = item.get("model_name")
        if name not in SUPPORTED or name in seen:
            continue
        seen.add(name)
        entry_path = item.get("entry_path")
        if not entry_path or not os.path.exists(entry_path):
            continue
        payload = _load_json(entry_path)
        model_path = payload.get("model_path")
        if payload.get("kind") != GAME_MODEL_KIND or not payload.get("leak_free"):
            print(f"Skipping {name}: not a leak-free game model ({entry_path})")
            continue
        if not model_path or not os.path.exists(model_path) or not _artifact_is_leak_free_game_model(model_path):
            print(f"Skipping {name}: artifact missing or fails the leakage guard ({model_path})")
            continue
        out.append({
            "model_name": name,
            "model_path": model_path,
            "registry_entry_path": entry_path,
            "score": float(_model_score(payload)),
            "trained_at": payload.get("trained_at"),
            "split_id": payload.get("split_id"),
            "split": payload.get("split"),
            "holdout": (payload.get("metrics") or {}).get("holdout") or {},
            "holdout_by_season": (payload.get("metrics") or {}).get("holdout_by_season") or {},
            "home_rate_reference": (payload.get("metrics") or {}).get("home_rate_reference") or {},
        })
    return out


def choose_champion(candidates, min_improvement=PROMOTION_MIN_IMPROVEMENT):
    baseline = next((c for c in candidates if c["model_name"] == BASELINE_NAME), None)
    if baseline is None:
        return None, None, "no leak-free baseline trained in this run; nothing promoted"
    same_split = [c for c in candidates if c.get("split_id") == baseline.get("split_id")]
    for c in candidates:
        if c not in same_split:
            print(f"Skipping {c['model_name']}: holdout {c.get('split_id')} differs from the baseline's {baseline.get('split_id')}")
    floor = (baseline.get("home_rate_reference") or {}).get("log_loss")
    baseline_ll = (baseline.get("holdout") or {}).get("log_loss")
    if floor is not None and baseline_ll is not None and float(baseline_ll) >= float(floor):
        return None, baseline, (
            f"baseline holdout log loss {float(baseline_ll):.4f} does not beat the home-win-rate prior "
            f"{float(floor):.4f}; nothing promoted"
        )
    best = min(same_split, key=lambda c: c["score"])
    if best is baseline:
        return baseline, baseline, f"baseline has the best holdout score ({baseline['score']:.6f})"
    if best["score"] <= baseline["score"] - min_improvement:
        return best, baseline, (
            f"{best['model_name']} score {best['score']:.6f} beats baseline {baseline['score']:.6f} "
            f"by at least {min_improvement:.6f} on holdout {baseline.get('split_id')}"
        )
    return baseline, baseline, (
        f"best challenger {best['model_name']} ({best['score']:.6f}) did not beat baseline "
        f"{baseline['score']:.6f} by {min_improvement:.6f}; keeping the simpler baseline"
    )


def promote_champion_model():
    if not os.path.exists(REGISTRY_INDEX_PATH):
        print(f"Registry index not found: {REGISTRY_INDEX_PATH}")
        return None
    candidates = eligible_candidates(_load_json(REGISTRY_INDEX_PATH).get("entries", []))
    if not candidates:
        print("No eligible leak-free game models found for promotion.")
        return None
    winner, baseline, reason = choose_champion(candidates)
    if winner is None:
        print(reason)
        return None

    incumbent = None
    if os.path.exists(CHAMPION_META_PATH):
        try:
            incumbent = _load_json(CHAMPION_META_PATH)
        except Exception:
            incumbent = None

    os.makedirs(os.path.dirname(CHAMPION_MODEL_PATH), exist_ok=True)
    shutil.copyfile(winner["model_path"], CHAMPION_MODEL_PATH)
    meta = {
        "champion_model_name": winner["model_name"],
        "champion_model_path": CHAMPION_MODEL_PATH,
        "source_model_path": winner["model_path"],
        "registry_entry_path": winner["registry_entry_path"],
        "kind": GAME_MODEL_KIND,
        "leak_free": True,
        "score": winner["score"],
        "trained_at": winner.get("trained_at"),
        "holdout": winner.get("holdout", {}),
        "holdout_by_season": winner.get("holdout_by_season", {}),
        "split_id": winner.get("split_id"),
        "split": winner.get("split"),
        "baseline_score": baseline["score"],
        "baseline_holdout": baseline.get("holdout", {}),
        "holdout_reference": {"home_rate": winner.get("home_rate_reference", {})},
        "beats_or_is_baseline": True,
        "candidates": [{k: c[k] for k in ("model_name", "score", "holdout")} for c in candidates],
        "previous_champion": {
            "model_name": (incumbent or {}).get("champion_model_name"),
            "score": (incumbent or {}).get("score"),
            "leak_free": bool((incumbent or {}).get("leak_free")),
            "note": "not compared: different holdout games, and pre-2026-12 champions used GAME_ID/SEASON_ID",
        } if incumbent else None,
        "promoted": True,
        "promotion_reason": reason,
        "promotion_min_improvement": PROMOTION_MIN_IMPROVEMENT,
    }
    with open(CHAMPION_META_PATH, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    print(f"Promoted champion model: {winner['model_name']} -> {CHAMPION_MODEL_PATH} ({reason})")
    return meta


def main():
    promote_champion_model()


if __name__ == "__main__":
    main()
