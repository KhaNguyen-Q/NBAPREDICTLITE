"""
Export a slim artifact bundle for the web API host.

Excludes huge training-only artifacts (player RF ~800MB, automl, torch LSTM).
Team win-prob serving needs only small pickles + inference CSVs.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

# Paths relative to repo root. Keep this list intentionally small.
SERVE_FILES = [
    "models/logistic_baseline.pkl",
    "models/xgb_tree_model.pkl",
    "models/champion_team_model.pkl",
    "models/champion_team_model_meta.json",
    # Slim HistGBM two-stage player model (~0.4MB); enable with LOAD_PLAYER_MODEL=1.
    "models/player_projection_model.pkl",
    "data/raw/upcoming_games.csv",
    "data/raw/injuries_latest.csv",
    "data/raw/injuries_raw.csv",
    "data/raw/players_raw.csv",
    "data/raw/player_game_logs_raw.csv",
    "data/raw/schedule_source_status.json",
    "data/raw/pipeline_status_latest.json",
    "data/processed/upcoming_inference_features.csv",
    "data/processed/games_with_features.csv",
    "reports/monitoring_report.json",
    "reports/prediction_quality_report.json",
    "config/nba_teams.json",
    "config/team_locations.json",
]

OPTIONAL_FILES = [
    "reports/calibration_baseline.csv",
    "reports/calibration_tree.csv",
    "reports/backtest_summary.csv",
    "reports/prediction_log.csv",
]


def _copy_file(src: Path, dest: Path) -> dict:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    size = src.stat().st_size
    return {"path": str(src.relative_to(ROOT)).replace("\\", "/"), "bytes": size, "ok": True}


def export_bundle(output_dir: Path, include_optional: bool = True) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    missing = []
    files = list(SERVE_FILES)
    if include_optional:
        files.extend(OPTIONAL_FILES)

    for rel in files:
        src = ROOT / rel
        if not src.exists():
            missing.append(rel)
            continue
        copied.append(_copy_file(src, output_dir / rel))

    total_bytes = sum(item["bytes"] for item in copied)
    manifest = {
        "exported_at_utc": datetime.now(timezone.utc).isoformat(),
        "bundle_root": str(output_dir),
        "file_count": len(copied),
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "copied": copied,
        "missing": missing,
        "excluded_by_design": [
            "models/automl_challenger.pkl",  # training/promotion source; champion copy is enough to serve
            "models/lstm_sequence_model.pt",
            "models/ensemble_meta.pkl",
        ],
        "notes": [
            "Deploy this bundle onto the API host under the app root (or sync into the same relative paths).",
            "Run API with SERVE_PROFILE=web. Set LOAD_PLAYER_MODEL=1 to enable the slim HistGBM player artifact.",
            "Player projections fall back to heuristic roster averages when the player model is not loaded.",
        ],
    }
    manifest_path = output_dir / "serve_bundle_manifest.json"
    with manifest_path.open("w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    return manifest


def main():
    parser = argparse.ArgumentParser(description="Export slim serve bundle for web API hosting")
    parser.add_argument(
        "--output",
        default=str(ROOT / "serve_bundle"),
        help="Output directory for the slim artifact tree",
    )
    parser.add_argument(
        "--no-optional",
        action="store_true",
        help="Skip optional report CSVs",
    )
    args = parser.parse_args()
    manifest = export_bundle(Path(args.output), include_optional=not args.no_optional)
    print(
        f"Exported {manifest['file_count']} files "
        f"({manifest['total_mb']} MB) -> {manifest['bundle_root']}"
    )
    if manifest["missing"]:
        print("Missing (skipped):")
        for path in manifest["missing"]:
            print(f"  - {path}")
    print(f"Manifest: {os.path.join(manifest['bundle_root'], 'serve_bundle_manifest.json')}")


if __name__ == "__main__":
    main()
