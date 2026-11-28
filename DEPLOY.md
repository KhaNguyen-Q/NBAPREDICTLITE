# Hybrid Deploy Guide (Streamlit Cloud + Slim API)

This project splits work the way production stat sites do:

| Layer | Where it runs | What it does |
|-------|---------------|--------------|
| **Batch / heavy lift** | Local machine, CI, or `scheduler` container | Ingest logs, build features, train/promote team models, export a slim serve bundle |
| **Fast serve refresh** | `PIPELINE_PROFILE=fast` job (hourly / pre-slate) | Schedule + injuries + inference features only — no full historical scrape/retrain |
| **Fast layer (API)** | Render / Railway / Fly / any container host | Load small team/player pickles + precomputed CSVs; answer `/predict/team` in ms |
| **UI** | Streamlit Community Cloud | Thin client; calls `API_URL`; no model load |

```text
[Nightly full pipeline] ---> models/*.pkl (team + slim player) + data/processed/*
         |                          |
         v                          v
[scripts/export_serve_bundle.py] --> serve_bundle/  (~tens of MB)
         |
         v
[API host: SERVE_PROFILE=web, optional LOAD_PLAYER_MODEL=1]
         ^
         |  HTTPS
[Streamlit Community Cloud: streamlit_app.py]
```

## Why this is hostable

- Team models (`logistic_baseline.pkl`, `xgb_tree_model.pkl`, champion) are tiny.
- Player projection uses **HistGradientBoosting** (two-stage minutes × rates), ~**0.4 MB** (was ~801 MB RandomForest).
- AutoML challenger no longer trains unconstrained RF; winner is typically logreg/XGB/HistGBM at **&lt;1 MB** (was ~94 MB RF).
- Streamlit Cloud never installs torch / nba-api; API serve image uses `requirements-serve.txt`.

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
LOAD_PLAYER_MODEL=1
STRICT_STARTUP_CHECKS=1
```

Sync `serve_bundle/` contents onto the host so these paths exist under the app root:

- `models/logistic_baseline.pkl`, `models/xgb_tree_model.pkl`, `models/champion_team_model.pkl`
- `models/player_projection_model.pkl` (~0.4 MB HistGBM; optional via `LOAD_PLAYER_MODEL`)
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

API defaults to web serve profile. Set `LOAD_PLAYER_MODEL=1` to load the slim HistGBM player artifact; otherwise projections use the heuristic roster path.

## 5. Model size notes (after shrink)

| Artifact | Before | After | Technique |
|----------|--------|-------|-----------|
| `player_projection_model.pkl` | ~801 MB (4× RF300 deep) | ~0.4 MB | HistGBM depth=5, early stopping |
| `automl_challenger.pkl` | ~94 MB (RF400) | &lt;1 MB | Drop RF; logreg / HistGBM / XGB |

Retrain locally:

```bash
python scripts/train_player_model.py
python scripts/train_automl_challenger.py
python scripts/model_promotion.py
```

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
