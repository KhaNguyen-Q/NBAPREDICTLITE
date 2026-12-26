<p align="center">
  <img src="docs/images/logo.png" width="220" alt="Court Oracle logo: a laurel-crowned profile in a shield over a basketball, with the COURT ORACLE wordmark">
</p>

<h1 align="center">Court Oracle</h1>

<p align="center">
  <strong>NBA win probabilities, explained.</strong><br>
  A daily slate of upcoming games with calibrated home/away chances, a per-game confidence range, player projections, and a short brief of why the model leaned that way.
</p>

<p align="center">
  <a href="https://nbapredictlite.vercel.app/">Live app</a>
  ·
  <a href="docs/deployment.md">Deploy guide</a>
  ·
  <a href="#how-the-model-works">How it works</a>
</p>

<p align="center">
  <a href="https://github.com/KhaNguyen-Q/NBAPREDICTLITE/actions/workflows/data-refresh.yml"><img src="https://github.com/KhaNguyen-Q/NBAPREDICTLITE/actions/workflows/data-refresh.yml/badge.svg" alt="Data refresh"></a>
  <a href="https://github.com/KhaNguyen-Q/NBAPREDICTLITE/actions/workflows/model-retrain.yml"><img src="https://github.com/KhaNguyen-Q/NBAPREDICTLITE/actions/workflows/model-retrain.yml/badge.svg" alt="Model retrain"></a>
  <a href="https://github.com/KhaNguyen-Q/NBAPREDICTLITE/actions/workflows/roster-sync-workflow.yml"><img src="https://github.com/KhaNguyen-Q/NBAPREDICTLITE/actions/workflows/roster-sync-workflow.yml/badge.svg" alt="Roster sync"></a>
</p>

The public UI is a Vite + React app on Vercel ([nbapredictlite.vercel.app](https://nbapredictlite.vercel.app/)). It talks to a FastAPI service on Render (`nbapredictlite.onrender.com`). Production data and model artifacts are published to a Cloudflare R2 bucket; the API pulls them on a timer. Predictions can be logged to Neon Postgres. This is a demo analytics app, not an official NBA product and not betting advice.

## Git Diagram

[![Architecture diagram of khanguyen-q/nbapredictlite](https://gitdiagram.com/khanguyen-q/nbapredictlite/diagram.png)](https://gitdiagram.com/khanguyen-q/nbapredictlite?utm_source=readme&utm_medium=picture)

## Screenshots

<p align="center">
  <img src="docs/images/home-light.png" alt="Court Oracle home page in light mode: standings rail, live scores, upcoming slate, model picker, top predictions and news" width="900">
</p>

<p align="center">
  <img src="docs/images/home-dark.png" alt="The same home page in dark mode" width="900">
</p>

A game page shows the two win probabilities, an 80% confidence range that varies by game, a brief, and the model used. Here Golden State at New Orleans is 64.8% for the home side, with an 80% range of 51.7%–76.0%:

<p align="center">
  <img src="docs/images/game-confidence.png" alt="Game page for Golden State at New Orleans, showing a 64.8% home win probability and an 80% range of 51.7% to 76.0%" width="900">
</p>

The explainability sheet lists the top features that pushed the probability, and it opens above the sticky side columns on desktop and on a phone:

<p align="center">
  <img src="docs/images/explainability-sheet.png" alt="Explainability sheet over the game page, with home and away feature contributions" width="900">
</p>

<p align="center">
  <img src="docs/images/home-mobile.png" alt="Home page on a 390-pixel phone" width="280">
  &nbsp;
  <img src="docs/images/explainability-sheet-mobile.png" alt="Explainability sheet on a 390-pixel phone" width="280">
</p>

<p align="center">
  <img src="docs/images/demo.gif" alt="Short demo: scroll the slate, open a game, open and close the explainability sheet" width="800">
</p>

## How the system is put together

```mermaid
flowchart LR
  subgraph clients [Clients]
    User[Browser]
  end
  subgraph vercel [Vercel]
    UI[Vite / React 19 UI]
  end
  subgraph render [Render]
    API[FastAPI]
  end
  subgraph dataPlane [Data plane]
    R2[Cloudflare R2<br>artifacts]
    Neon[(Neon Postgres<br>prediction log + rosters)]
    Worker[public-data-worker<br>schedule snapshot]
  end
  subgraph gha [GitHub Actions]
    Refresh["Data refresh<br>every 3 hours"]
    Retrain["Model retrain<br>Mondays 08:00 UTC"]
    Rosters["Roster sync<br>1st of the month 09:00 UTC"]
  end
  User --> UI
  UI -->|HTTPS /predict/team, slate, standings| API
  UI -.->|optional first paint| Worker
  Worker --> R2
  API --> R2
  API --> Neon
  Refresh --> R2
  Retrain --> R2
  Rosters --> Neon
```

| Piece | Where it runs | Role |
| --- | --- | --- |
| Public UI | Vercel (`frontend/`, `nbapredictlite.vercel.app`) | Daily slate, game pages, explainability |
| API | Render (`api/`, Docker image from `Dockerfile`) | Predictions, standings, live scores, health |
| Artifacts | Cloudflare R2 | Games, features, trained models, registry |
| Public snapshot | Cloudflare Worker (`public-data-worker/`) | Cached schedule JSON the UI can read first |
| Prediction log & rosters | Neon Postgres | Logged predictions; ESPN roster tables |
| Data refresh | GitHub Actions, every 3 hours (`0 */3 * * *`) | Ingest, features, publish to R2 |
| Model retrain | GitHub Actions, Mondays at 08:00 UTC | Train, promotion gate, publish |
| Roster sync | GitHub Actions, 09:00 UTC on the 1st of each month | Change-only ESPN roster updates into Neon |

The optional Streamlit app (`streamlit_app.py`) is an ops dashboard (monitoring, pipeline status, calibration). It is not the public Court Oracle UI.

## Data pipeline

```mermaid
flowchart TD
  ESPN[ESPN public APIs] --> Ingest
  NBA[nba_api] --> Ingest
  Ingest["scripts/espn_ingest.py, fetch_schedule, fetch_players, fetch_player_logs, fetch_injuries, fetch_availability"] --> Raw["data/raw/*.csv"]
  Raw --> Feat["scripts/build_features.py<br>and build_inference_features.py"]
  Feat --> Processed["data/processed/games_with_features.csv<br>upcoming_inference_features.csv"]
  Processed --> Train["train_baseline, train_tree_model,<br>train_automl_challenger, train_player_model"]
  Train --> Calib[Platt calibration on a later window]
  Calib --> Gate["scripts/model_promotion.py<br>challenger must beat baseline by 0.005"]
  Gate --> Publish["scripts/r2_sync.py publishes a release"]
  Publish --> R2[Cloudflare R2]
  R2 --> API["API pulls on startup and every ARTIFACT_SYNC_MINUTES"]
```

Daily refresh uses the fast profile (schedule, injuries, availability, inference features). The weekly retrain runs the full training stack, then the promotion gate. The API never scrapes NBA.com and never trains; it only loads artifacts.

## Prediction request flow

```mermaid
sequenceDiagram
  participant UI as React UI
  participant API as FastAPI
  participant Art as Local artifacts from R2
  participant ESPN as ESPN (standings / live / headlines)
  UI->>API: POST /predict/team (game id, home, away, model)
  API->>Art: Load leak-free features for that game
  API->>Art: Score with the chosen model (default: champion)
  API->>API: Platt-calibrate the raw logit
  API->>API: Build the 80% logit-space interval
  API->>Art: Player projections, then projection invariants
  API->>ESPN: Optional headlines for the brief
  API-->>UI: Win probs, range, brief, explainability, projections
```

`POST /predict` (a raw feature vector) is disabled and returns **410**. Use `/predict/team` for a scheduled game. `/predict/sample` runs that path on the first upcoming game.

## How the model works

After each retrain, the **champion** candidate is scored on the same holdout games. The logistic **baseline** stays champion unless a challenger beats it by at least **0.005** on the promotion score. That score is a weighted blend of holdout log loss (0.45), holdout Brier (0.30), and the same two metrics averaged over rolling time-based CV folds (0.15 and 0.10). Lower is better.

On 2026-27 games in that holdout only, the champion's log loss is 0.648 and accuracy is 0.602 (329 games). Training used 4,744 games (2022-01-01 to 2025-06-05); Platt calibration used 964 games (2025-06-08 to 2026-03-09).

**Features.** Only pre-tip-off form and schedule can enter a model. Form is rolling team stats (points, rebounds, assists, shooting percentages, plus-minus, win streak) turned into home-minus-away edges. Schedule is rest days, back-to-backs, travel distance, timezone shift, and a fatigue index, on each side. The baseline uses a smaller set (8 columns): last-10 points, rebounds, assists and plus-minus edges, plus rest and back-to-back for each team. The tree and AutoML models use the full 25-column set. Identifiers (`GAME_ID`, `SEASON_ID`, team and player ids) and same-game box-score stats are denylisted; `GAME_ID` is used only to pair the two rows of a game.


**Player projections.** When the player model is loaded, each player gets minutes and counting-stat projections. `api/services/projection_math.py` then enforces invariants: a ~10-man rotation whose minutes sum to 240, counting stats that scale with minutes, a coherent team box (points = 2×FGM + 3PM + FTM, OREB + DREB = REB, assists never exceed FGM), confidence intervals that contain the point estimate, and a projected margin that cannot favour the underdog given the win probability. If an invariant still fails, the block is marked `degraded`.

## API

The FastAPI title is **Court Oracle API**. Docs are at `/docs` when `API_DOCS_ENABLED` is on. Rate limiting applies to the predict routes (`PREDICT_RATE_LIMIT_PER_MINUTE`). Diagnostic routes need `ADMIN_API_TOKEN` (header `X-Admin-Token`) unless `DIAGNOSTICS_PUBLIC` is set.

| Method | Path | Access | Purpose |
| --- | --- | --- | --- |
| `GET` | `/` | Public | Service name and basic info |
| `GET` | `/health` | Public | Liveness, data/model versions |
| `GET` | `/models` | Public | Catalog of models, labels, and `same_as` when two slots are the same artifact |
| `GET` | `/upcoming-games` | Public | Upcoming slate |
| `GET` | `/news` | Public | API copy of the R2 snapshot; the frontend prefers `public/news.json` from public-data-worker |
| `GET` | `/standings` | Public | ESPN standings (cached) |
| `GET` | `/games/live` | Public | ESPN scoreboard |
| `GET` | `/games/live/{event_id}/boxscore` | Public | Box score for one ESPN event |
| `GET` | `/players/{player_id}/photo` | Public | NBA CDN headshot for a person id |
| `POST` | `/predict/team` | Rate-limited | Win probability, range, brief, explainability, optional player projections |
| `GET` | `/predict/sample` | Rate-limited | `/predict/team` on the first upcoming game |
| `POST` | `/predict` | Rate-limited | Disabled; returns 410 |
| `GET` | `/features`, `/sample-features`, `/monitoring`, `/prediction-quality`, `/pipeline-status` | Diagnostics | Training features and ops reports |

## Repository layout

```text
├── api/                     FastAPI app and services
├── frontend/                Vite + React 19 UI (Vercel)
│   └── public/brand/        Logo, favicons, Open Graph image
├── scripts/                 Ingest, features, train, promote, R2, roster sync
├── models/                  Cold-start team models + registry (large player/AutoML pickles stay on R2)
├── data/                    Seed CSVs for local boots; production is the R2 release
├── tests/                   Pytest suite
├── docs/                    Deployment guide and README images
├── config/                  Team metadata
├── public-data-worker/      Cloudflare Worker for the public schedule snapshot
├── streamlit_app.py         Optional ops dashboard
├── requirements.txt         Local default (pulls requirements-train.txt)
├── requirements-serve.txt   Slim API image (Render / Dockerfile)
├── requirements-batch.txt   GitHub Actions data refresh and retrain
├── requirements-train.txt   Full local training
├── requirements-test.txt    Pytest
├── requirements-streamlit.txt
├── Dockerfile               API image
├── Dockerfile.train         Training / pipeline / Streamlit image
├── docker-compose.yml       API + scheduler + Streamlit + local Postgres
└── .github/workflows/       Data refresh, model retrain, roster sync
```

## Local setup

Python **3.11** is what Docker and GitHub Actions use. Node **20+** is enough for the UI (this repo is also fine on current Node).

**API**

```bash
python3.11 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-test.txt
# For training or Streamlit as well:
# pip install -r requirements.txt

export STRICT_STARTUP_CHECKS=0     # don't fail boot if a heavy optional pickle is missing
export REFRESH_SCHEDULE_ON_STARTUP=0
export LOAD_PLAYER_MODEL=1
uvicorn api.main:app --reload --host 127.0.0.1 --port 8000
```

Health check: `curl http://127.0.0.1:8000/health`.

**Frontend**

```bash
cd frontend
cp .env.example .env               # VITE_API_URL=/api, proxied to port 8000
npm install
npm run dev                        # http://127.0.0.1:5173
```


## Testing

```bash
# from the repo root, with requirements-test.txt installed
python -m pytest

cd frontend
npx tsc -b
npm run build
# npm run lint   # oxlint; current warnings match main and are unrelated to this docs work
```

Playwright smoke scripts live under `frontend/scripts/` (`smoke-ui.mjs`, `qa-full-site.mjs`, and similar). They are manual checks, not part of `npm test`.

## Deployment and workflows

The production path is: Actions publish a release to R2 → the Render API pulls it → Vercel serves the UI, which calls the API. Step-by-step host setup is in [docs/deployment.md](docs/deployment.md).

| Workflow file | Name in Actions | Schedule (UTC) | What it does |
| --- | --- | --- | --- |
| `data-refresh.yml` | Data refresh | `0 */3 * * *` and manual | Fast ingest + inference features, publish to R2 |
| `model-retrain.yml` | Model retrain | `0 8 * * 1` (Mondays) and manual | Train, run the promotion gate, publish if it passes |
| `roster-sync-workflow.yml` | Roster sync | `0 9 1 * *` (1st of the month) and manual | ESPN roster sync into Neon, change-only fetches |

**Model retrain inputs** (when you run it by hand):

- `require_fresh_games` — leave checked. The run only publishes if the data includes a game from the last 3 days. Uncheck it only in the offseason, when that gate would always fail.
- `skip_heavy_train` — leave unchecked so the player model and the AutoML challenger are trained too.

**Roster sync.** After the workflow file is on `main`, run it once by hand to seed production. Later runs (monthly, or manual) compare a lightweight checksum and only re-fetch players who changed. Tables: `roster_players`, `roster_team_state`, `roster_changes`.

## Limitations and disclaimer

Court Oracle is a demonstration sports-analytics app. It is not affiliated with, endorsed by, or sponsored by the NBA or its teams. Outputs are experimental estimates, not official statistics or betting odds. Do not use them as the sole basis for a wager.

Other known limits, checked against the code and recent reviews:

- `/404.html` returns HTTP 200 because of how Vercel serves the custom 404 file.
- The home-page Latest News card shows headlines from the snapshot written by Data refresh (every 3 hours). Until the first refresh after this change is published, the card says headlines are unavailable.
- Champion and Baseline are the same model whenever the promotion gate keeps the baseline; the UI says so instead of inventing a second model.
- The most precise per-game interval needs artifacts that include an `uncertainty` block. Until a retrain that writes that block has been published to R2, the API uses an approximate interval that still varies by game.
- Seed CSVs and model pickles in git are for local and cold-start boots. Production should follow the R2 release, not a hand-edited `data/` tree.

## License

The repository does not include a license file.
