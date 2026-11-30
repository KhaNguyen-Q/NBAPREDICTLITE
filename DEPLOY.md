# Three-Surface Deploy Guide (API + React + Streamlit Ops)

This project splits work the way production stat sites do:

| Layer | Where it runs | What it does |
|-------|---------------|--------------|
| **Batch / heavy lift** | Local machine, CI, or `scheduler` container | Ingest logs, build features, train/promote team models, export a slim serve bundle |
| **Fast serve refresh** | `PIPELINE_PROFILE=fast` job (hourly / pre-slate) | Schedule + injuries + inference features only — no full historical scrape/retrain |
| **Fast layer (API)** | Render / Railway / Fly / any container host | Load small team/player pickles + precomputed CSVs; answer `/predict/team` in ms |
| **Public UI** | Vercel (or any static host) | React app in `frontend/`; calls `VITE_API_URL` |
| **Ops UI** | Streamlit Community Cloud | Monitoring, pipeline, smoke, calibration; calls `API_URL` |

```text
[Nightly full pipeline] ---> models/*.pkl (team + slim player) + data/processed/*
         |                          |
         v                          v
[scripts/export_serve_bundle.py] --> serve_bundle/  (~tens of MB)
         |
         v
[API host: Dockerfile.serve, SERVE_PROFILE=web, CORS_ORIGINS=...]
         ^
         |  HTTPS
   +-----+------+
   |            |
[Vercel React]  [Streamlit Cloud ops]
 frontend/       streamlit_app.py
 VITE_API_URL    API_URL
```

## Why this is hostable

- Team models (`logistic_baseline.pkl`, `xgb_tree_model.pkl`, champion) are tiny.
- Player projection uses **HistGradientBoosting** (two-stage minutes × rates), ~**0.4 MB** (was ~801 MB RandomForest).
- AutoML challenger no longer trains unconstrained RF; winner is typically logreg/XGB/HistGBM at **&lt;1 MB** (was ~94 MB RF).
- Streamlit Cloud never installs torch / nba-api; API serve image uses `requirements-serve.txt`.
- The public React UI is a static Vite build — no model load in the browser.

> **Note:** Cursor Cloud Agents were blocked for this repo because the GitHub App is not installed on the remote. Local development on `cursor/shrink-model-artifacts` is the supported path until the App is installed.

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

## 2. API host — Render (fast layer)

Build the slim image:

```bash
docker build -f Dockerfile.serve -t nba-api-serve .
```

Runtime env (required / recommended):

```text
SERVE_PROFILE=web
LOAD_PLAYER_MODEL=1
STRICT_STARTUP_CHECKS=1
CORS_ORIGINS=https://YOUR-VERCEL-APP.vercel.app,http://localhost:5173,http://127.0.0.1:5173
```

`CORS_ORIGINS` is a comma-separated allowlist consumed by `CORSMiddleware` in `api/main.py`. If unset, local Vite origins `http://localhost:5173` and `http://127.0.0.1:5173` are allowed by default. Add your Vercel production (and preview) origins in production.

Sync `serve_bundle/` contents onto the host so these paths exist under the app root:

- `models/logistic_baseline.pkl`, `models/xgb_tree_model.pkl`, `models/champion_team_model.pkl`
- `models/player_projection_model.pkl` (~0.4 MB HistGBM; optional via `LOAD_PLAYER_MODEL`)
- `data/raw/upcoming_games.csv`
- `data/processed/upcoming_inference_features.csv`
- plus injuries / players / reports listed in `scripts/export_serve_bundle.py`

Expose HTTPS (Render/Railway/Fly). Example health check: `GET /health`.

Do **not** commit oversized artifacts such as legacy `models/automl_challenger.pkl` or a bloated `models/player_projection_model.pkl` into git — rebuild via training scripts / `export_serve_bundle.py`.

## 3. Public UI — Vercel (React)

1. Root directory: `frontend`
2. Build command: `npm run build`
3. Output directory: `dist`
4. Environment variable (build-time):

```text
VITE_API_URL=https://YOUR-API-HOST.example.com
```

See `frontend/README.md` and `frontend/.env.example`.

Routes:

- `/` — slate from `GET /upcoming-games` + live strip from `GET /games/live` (poll every 2 min)
- `/game/:gameId` — detail from `POST /predict/team`
- Standings rail — `GET /standings?conference=east|west|all`
- Player faces — NBA CDN via `photo_url` / `GET /players/{id}/photo` (PERSON_ID; never Google)

### Live data upstream (ESPN public, no key)

| Endpoint | Upstream | Cache TTL (env override) |
|----------|----------|---------------------------|
| `GET /standings` | `https://site.api.espn.com/apis/v2/sports/basketball/nba/standings` | ~10 min (`STANDINGS_TTL_SECONDS`) |
| `GET /games/live` | `https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard` | ~2 min (`LIVE_SCORES_TTL_SECONDS`) |
| `GET /players/{id}/photo` | `https://cdn.nba.com/headshots/nba/latest/260x190/{PERSON_ID}.png` | resolved URL only |

Optional env: `STANDINGS_PROVIDER=espn`, `LIVE_SCORES_PROVIDER=espn`, `NBA_HEADSHOT_URL_TEMPLATE`. Frontend animates score digits on change (tick/roll) after each poll.

Monitoring, pipeline status, smoke tests, and calibration are **not** in React — use Streamlit ops.

## 4. Streamlit Community Cloud (ops / monitoring)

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

Streamlit is the **ops** surface (monitoring, pipeline, smoke, calibration). The public product UI is the React app.

## 5. Local smoke

```bash
# Terminal 1 — API
uvicorn api.main:app --reload --host 127.0.0.1 --port 8000

# Terminal 2 — public UI
cd frontend
cp .env.example .env   # if needed
npm install
npm run dev

# Terminal 3 — ops UI (optional)
streamlit run streamlit_app.py
```

Checks:

1. `GET http://127.0.0.1:8000/health`
2. `GET /standings?conference=east` and `GET /games/live` return JSON
3. Open http://localhost:5173 — slate + standings (no “sample standings” banner) + scores when available
4. Open a game — win probs, confidence drivers, player tables with NBA headshots, advisory brief, explainability
5. Streamlit sidebar still shows monitoring / pipeline / smoke

Compose parity:

```bash
docker compose up --build api streamlit
# optional batch:
docker compose up -d scheduler
```

API auto-loads the slim HistGBM player artifact when `models/player_projection_model.pkl` exists (override with `LOAD_PLAYER_MODEL=0/1`). If the model is off, projections use a **role-weighted last-10 form heuristic** (never equal roster split) and set `projection_status=degraded_heuristic`.

## 6. Model size notes (after shrink)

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
| `frontend/` | Public Vite + React + TypeScript UI |
| `frontend/.env.example` | `VITE_API_URL` |
| `streamlit_app.py` | Ops / monitoring UI |
| `api/main.py` | Shared FastAPI (+ `CORS_ORIGINS`) |
| `api/services/` | ESPN standings/scores + NBA CDN photo helpers |
| `requirements-streamlit.txt` | Streamlit Cloud |
| `requirements-serve.txt` | API host |
| `requirements-train.txt` | Local/CI batch + training |
| `Dockerfile.serve` | Slim API image |
| `scripts/export_serve_bundle.py` | Build deployable artifact tree |
| `scripts/update_pipeline.py` | `PIPELINE_PROFILE=full\|fast` |
| `DEPLOY.md` | This guide |
