# Hybrid Deploy Guide (Streamlit Cloud + Slim API)

This project splits work the way production stat sites do:

| Layer | Where it runs | What it does |
|-------|---------------|--------------|
| **Batch / heavy lift** | Local machine, CI, or `scheduler` container | Ingest logs, build features, train/promote team models, export a slim serve bundle |
| **Fast serve refresh** | `PIPELINE_PROFILE=fast` job (hourly / pre-slate) | Schedule + injuries + inference features only — no retrain, no 800MB player model |
| **Fast layer (API)** | Render / Railway / Fly / any container host | Load small team pickles + precomputed CSVs; answer `/predict/team` in ms |
| **UI** | Streamlit Community Cloud | Thin client; calls `API_URL`; no model load |

```text
[Nightly full pipeline] ---> models/*.pkl (team) + data/processed/*
         |                          |
         v                          v
[scripts/export_serve_bundle.py] --> serve_bundle/  (~tens of MB, not ~800MB)
         |
         v
[API host: SERVE_PROFILE=web, LOAD_PLAYER_MODEL=0]
         ^
         |  HTTPS
[Streamlit Community Cloud: streamlit_app.py]
```

## Why this is hostable

- Team models (`logistic_baseline.pkl`, `xgb_tree_model.pkl`, champion) are tiny.
- The ~801MB `player_projection_model.pkl` is **not** loaded on the web API (`LOAD_PLAYER_MODEL=0`).
- Player projections (if toggled on) use the existing **heuristic** roster path until a slim model exists.
- Streamlit Cloud never installs torch / xgboost / nba-api.

## 1. Batch jobs (heavy lift)

Full refresh + optional team retrain (skip heavy player/automl by default in compose):

```bash
# Full ingest + features (local / CI)
PIPELINE_PROFILE=full PIPELINE_SKIP_HEAVY_TRAIN=1 python scripts/update_pipeline.py

# Export slim artifacts for the API host
python scripts/export_serve_bundle.py --output serve_bundle
```

Fast pre-slate refresh (no historical scrape, no train):

```bash
PIPELINE_MODE=once PIPELINE_PROFILE=fast python scripts/update_pipeline.py
# or via compose:
docker compose --profile refresh run --rm serve_refresh
```

## 2. API host (fast layer)

Build the slim image:

```bash
docker build -f Dockerfile.serve -t nba-api-serve .
```

Runtime env (required):

```text
SERVE_PROFILE=web
LOAD_PLAYER_MODEL=0
STRICT_STARTUP_CHECKS=1
```

Sync `serve_bundle/` contents onto the host so these paths exist under the app root:

- `models/logistic_baseline.pkl`, `models/xgb_tree_model.pkl` (and champion if used)
- `data/raw/upcoming_games.csv`
- `data/processed/upcoming_inference_features.csv`
- plus injuries / players / reports listed in `scripts/export_serve_bundle.py`

Expose HTTPS (Render/Railway/Fly). Example health check: `GET /health`.

CORS: Streamlit Cloud calls your public API URL from the browser/server; if you hit CORS issues later, add an explicit allowlist middleware — Community Cloud server-side `requests` usually avoids browser CORS.

## 3. Streamlit Community Cloud (UI)

1. Push this repo to GitHub.
2. Create an app on [share.streamlit.io](https://share.streamlit.io):
   - **Main file:** `streamlit_app.py`
   - **Python requirements:** `requirements-streamlit.txt`
3. In app secrets / environment:

```toml
# .streamlit/secrets.toml  (Cloud secrets UI)
API_URL = "https://YOUR-API-HOST.example.com"
```

Or set env `API_URL` to the same value. The sidebar also lets you override the URL.

Streamlit Cloud only needs: UI code, `config/nba_teams.json`, and the slim requirements. All predictions come from the API.

## 4. Local parity

```bash
docker compose up --build api streamlit
# optional batch:
docker compose up -d scheduler
```

API defaults to web serve profile (no player model load). Toggle “Include Player Projection (heuristic)” in the UI if you want roster averages.

## 5. Later: slim player projections

When you reintroduce player projections on the web host:

1. Retrain with a compact model (e.g. HistGradientBoosting / small XGBoost), target **&lt;25MB**.
2. Set `LOAD_PLAYER_MODEL=1` only after the new artifact is in the serve bundle.
3. Keep the heuristic path as fallback (already wired in `api/main.py`).

## File map

| File | Role |
|------|------|
| `requirements-streamlit.txt` | Streamlit Cloud |
| `requirements-serve.txt` | API host |
| `requirements-train.txt` | Local/CI batch + training |
| `Dockerfile.serve` | Slim API image |
| `scripts/export_serve_bundle.py` | Build deployable artifact tree |
| `scripts/update_pipeline.py` | `PIPELINE_PROFILE=full\|fast` |
| `DEPLOY.md` | This guide |
