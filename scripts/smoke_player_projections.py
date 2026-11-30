"""
Acceptance smoke for player projections (AT1–AT6 from prediction-algorithm-audit).

Run with API already up, or import api.main in-process (default).
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _available_players(block):
    players = (block or {}).get("players") or []
    return [
        p for p in players
        if str(p.get("availability", "")).lower() not in {"out"}
        and float(p.get("availability_multiplier", 1.0) or 0.0) > 0.0
    ]


def _nunique(vals):
    return len({round(float(v), 4) for v in vals})


def _side_stats(block):
    avail = _available_players(block)
    mins = [float(p.get("projected_minutes", 0) or 0) for p in avail]
    pts = [float(p.get("projected_points", 0) or 0) for p in avail]
    sources = Counter(str(p.get("projection_source")) for p in avail)
    return {
        "n_available": len(avail),
        "nunique_min": _nunique(mins),
        "nunique_pts": _nunique(pts),
        "sum_min": sum(mins),
        "max_pts": max(pts) if pts else 0.0,
        "median_pts": sorted(pts)[len(pts) // 2] if pts else 0.0,
        "sources": dict(sources),
        "status": (block or {}).get("projection_status"),
        "max_player_min": max(mins) if mins else 0.0,
    }


def _predict_inprocess(home_id, away_id, game_id, model="baseline"):
    from api.main import TeamPredictionRequest, predict_team

    return predict_team(
        TeamPredictionRequest(
            home_team_id=int(home_id),
            away_team_id=int(away_id),
            game_id=str(game_id),
            model=model,
            include_player_projection=True,
            include_headlines=False,
        )
    )


def main():
    # Prefer model-on unless explicitly disabled for AT1 degraded path.
    os.environ.setdefault("STRICT_STARTUP_CHECKS", "0")
    force_off = os.environ.get("SMOKE_FORCE_PLAYER_MODEL_OFF", "0").strip().lower() in {"1", "true", "yes"}
    if force_off:
        os.environ["LOAD_PLAYER_MODEL"] = "0"
    else:
        os.environ.setdefault("LOAD_PLAYER_MODEL", "1")

    # Import after env set
    import importlib
    import api.main as api_main

    importlib.reload(api_main)

    from api.main import _load_upcoming_games_df, health, player_projection_artifact

    health_payload = health()
    print("[AT4] health:", json.dumps(health_payload, indent=2))
    if not force_off:
        assert health_payload.get("player_projection_model_loaded") is True, "AT4 failed: model not loaded"
        assert player_projection_artifact is not None

    games = _load_upcoming_games_df().sort_values("GAME_DATE").head(5)
    assert len(games) >= 3, "Need ≥3 upcoming games for AT2"

    results = []
    for _, g in games.iterrows():
        home = int(g["HOME_TEAM_ID"])
        away = int(g["AWAY_TEAM_ID"])
        gid = str(g["GAME_ID"])
        resp = _predict_inprocess(home, away, gid)
        home_block = (resp.get("projected_player_performance") or {}).get("home") or {}
        away_block = (resp.get("projected_player_performance") or {}).get("away") or {}
        home_s = _side_stats(home_block)
        away_s = _side_stats(away_block)
        results.append({"game_id": gid, "home": home_s, "away": away_s, "home_status": home_block.get("projection_status"), "away_status": away_block.get("projection_status")})
        print(f"game={gid} home={home_s} away={away_s}")

    if force_off:
        # AT1: must not be silent equal-split of Available players
        for row in results:
            for side in ("home", "away"):
                s = row[side]
                if s["n_available"] >= 8:
                    assert s["nunique_min"] >= 5 or s["status"] in {"unavailable", "degraded_heuristic"}, (
                        f"AT1 identical minutes still present: {row['game_id']} {side} {s}"
                    )
                    assert s["nunique_pts"] >= 5 or s["status"] in {"unavailable", "degraded_heuristic"}, (
                        f"AT1 identical points still present: {row['game_id']} {side} {s}"
                    )
                    # Equal-split would have nunique==1 for Available
                    assert s["nunique_min"] > 1 and s["nunique_pts"] > 1, (
                        f"AT1 fail: constant fill detected {row['game_id']} {side}"
                    )
        print("AT1 PASS (degraded heuristic diversified)")
    else:
        # AT2 uniqueness under model-on
        checked = 0
        for row in results[:5]:
            for side in ("home", "away"):
                s = row[side]
                model_share = s["sources"].get("player_model", 0)
                if s["n_available"] >= 10 and model_share >= 0.8 * s["n_available"]:
                    checked += 1
                    assert s["nunique_min"] >= 8, f"AT2 minutes uniqueness fail {row['game_id']} {side}: {s}"
                    assert s["nunique_pts"] >= 8, f"AT2 points uniqueness fail {row['game_id']} {side}: {s}"
                    assert (s["max_pts"] - s["median_pts"]) >= 5.0, f"AT2 star-bench gap fail {row['game_id']} {side}: {s}"
                # AT6 minutes budget
                if s["n_available"] >= 8:
                    assert 200.0 <= s["sum_min"] <= 280.0, f"AT6 minutes budget soft fail {row['game_id']} {side}: {s}"
                    assert s["max_player_min"] <= 48.0, f"AT6 cap fail {row['game_id']} {side}: {s}"
        assert checked >= 1, "AT2: no team-side met model coverage gate"
        print(f"AT2/AT6 PASS (checked_sides={checked})")

    out_path = os.path.join(ROOT, "reports", "_smoke_player_projections.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"force_off": force_off, "health": health_payload, "results": results}, fh, indent=2)
    print(f"Wrote {out_path}")
    print("SMOKE_PLAYER_PROJECTIONS: PASS")


if __name__ == "__main__":
    main()
