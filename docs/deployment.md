# Court Oracle deploy guide (R2 + Render + Vercel)

Production is split into three parts that only talk to each other through a Cloudflare R2 bucket and HTTPS:

| Part | Where it runs | What it does |
|------|---------------|--------------|
| **Batch jobs** | GitHub Actions | `data-refresh.yml` every 3h (fast pipeline, publishes the **data** channel); `model-retrain.yml` weekly (full pipeline + retrain, publishes **models** and data only if the promotion gate passes) |
| **Artifact store** | Cloudflare R2 | Single source of truth. Versioned releases per channel; `latest.json` points at the current one |
| **API** | Render (Docker, `Dockerfile`) | Read-only FastAPI. Pulls the latest releases at startup and every `ARTIFACT_SYNC_MINUTES`, hot-reloads models on change. Never scrapes NBA.com or trains |
| **Public UI** | Vercel | Static Vite/React build in `frontend/`, calls the API at `VITE_API_URL` |
| **Ops UI** (optional) | Streamlit Community Cloud | `streamlit_app.py`, calls `API_URL` |

```mermaid
flowchart LR
    subgraph actions [GitHub Actions]
        dataJob["data-refresh.yml<br/>cron 0 */3 * * *<br/>fast pipeline"]
        modelJob["model-retrain.yml<br/>cron 0 8 * * 1<br/>full pipeline + promotion gate"]
    end
    subgraph r2 [Cloudflare R2 bucket]
        dataRel["data/latest.json<br/>data/releases/VERSION/"]
        modelRel["models/latest.json<br/>models/releases/VERSION/"]
    end
    subgraph render [Render web service]
        api["FastAPI read-only"]
        syncTask["artifact sync<br/>every ARTIFACT_SYNC_MINUTES"]
    end
    vercel["Vercel: React static build"]

    r2 -->|"pull --channel all"| dataJob
    r2 -->|"pull --channel all"| modelJob
    dataJob -->|"publish --channel data"| dataRel
    modelJob -->|"publish --channel models + data"| modelRel
    syncTask -->|"poll latest.json, download on change"| r2
    syncTask -->|"atomic swap + model reload"| api
    vercel -->|"HTTPS VITE_API_URL"| api
```

## How the artifact store works

`scripts/r2_sync.py` publishes and pulls two independent channels. The file lists live in `scripts/artifact_manifest.py`:

- **data** (`DATA_FILES`): raw build inputs (`games_raw.csv`, `odds_raw.csv`, players, player logs, injuries), `upcoming_games.csv`, `schedule_source_status.json`, `pipeline_status_latest.json`, `games_with_features.csv`, `upcoming_inference_features.csv`, and the monitoring and prediction-quality reports.
- **models** (`MODEL_FILES`): `logistic_baseline.pkl`, `xgb_tree_model.pkl`, `champion_team_model.pkl`, `champion_team_model_meta.json`, `player_projection_model.pkl`, and `tree_probability_calibration.json`.

`config/*.json` is baked into the image and is not published.

Bucket layout:

```text
<bucket>/
  data/latest.json                       manifest of the current data release (written last)
  data/releases/<YYYYMMDDTHHMMSSZ>/...   files + manifest.json
  models/latest.json
  models/releases/m-<YYYYMMDDTHHMMSSZ>/...
```

- `publish` uploads every file under a new release prefix, writes the release `manifest.json` (with sha256 and size for each file), then writes `latest.json`. Readers only follow `latest.json`, so they never see a half-uploaded release.
- `publish` refuses to run if the required files are missing. For data that means `upcoming_games.csv` and `upcoming_inference_features.csv`; for models it means at least one team pickle. With `--require-future-games`, it also refuses (exit code 2) unless `upcoming_games.csv` has a `GAME_DATE` of today (UTC) or later.
- `publish` keeps the newest 5 releases by default (`--keep N`; `--keep 0` disables pruning) and never deletes the release that `latest.json` points at.
- `pull` downloads into a temp dir, verifies every sha256, then moves files into place with `os.replace`. Files whose local hash already matches are skipped.
- A data refresh never touches model files, and the reverse is also true.

## One-time setup (in order)

### 1. Create the R2 bucket

In the Cloudflare dashboard, go to **R2 Object Storage**, then **Create bucket** (for example `nba-artifacts`). `r2_sync.py` does **not** create buckets. Note your **Account ID**, which appears in the R2 overview and in the S3 endpoint `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`.

### 2. Create two R2 API tokens

Go to **R2**, then **Manage R2 API Tokens**, then **Create API token**, and scope both tokens to this bucket:

| Token | Permission | Used by |
|-------|-----------|---------|
| CI token | **Object Read & Write** | GitHub Actions (publish, prune, rollback) and your local seed/rollback commands |
| Render token | **Object Read only** | Render API (pull only) |

Each token gives you an Access Key ID and a Secret Access Key. The secret is shown only once.

### 3. Add GitHub repository secrets

Go to **Settings**, then **Secrets and variables**, then **Actions**, and add these four secrets with the read-write token:

- `R2_ACCOUNT_ID`
- `R2_ACCESS_KEY_ID`
- `R2_SECRET_ACCESS_KEY`
- `R2_BUCKET`

Both workflows fail fast with a "Missing R2 secrets" error if any of them is empty.

Optional secrets: `DATABASE_URL` (step 9, use Neon's *pooled* connection string) and `NBA_API_PROXY` (a residential proxy for stats.nba.com; see Known limitations).

### 4. Refresh the local schedule

`publish --require-future-games` refuses stale data, and the API's upcoming slate comes from `upcoming_games.csv`, so make sure it contains games dated today or later before you seed:

```powershell
$env:PIPELINE_MODE = "once"; $env:PIPELINE_PROFILE = "fast"
py -3 scripts/update_pipeline.py
```

This refreshes the schedule, availability, inference features, and reports. It does not retrain anything.

### 5. Seed R2 from your local files

Set the read-write credentials **for the current PowerShell session only**. `r2_sync.py` also reads a repo-root `.env` (ignored by git), but a session-only variable keeps the read-write secret off disk.

```powershell
$env:R2_ACCOUNT_ID = "<account id>"
$env:R2_ACCESS_KEY_ID = "<read-write access key id>"
$env:R2_SECRET_ACCESS_KEY = "<read-write secret>"
$env:R2_BUCKET = "nba-artifacts"

py -3 scripts/r2_sync.py publish --channel models
py -3 scripts/r2_sync.py publish --channel data --require-future-games
py -3 scripts/r2_sync.py status
```

`status` prints `latest.json` for both channels. Check that both show a `version` and the expected file count. Seed **before** deploying Render: with `STRICT_STARTUP_CHECKS=1`, an empty bucket means no models and no inference CSVs, so the service fails its startup checks.

When you're done, close the shell or clear the variables (`Remove-Item Env:R2_*`). Otherwise a local `uvicorn` started from the same shell will sync from R2 instead of scraping (see Local development below).

### 6. Deploy the API on Render (Blueprint)

1. In Render, go to **New**, then **Blueprint**, and select this repo. Render reads `render.yaml` and creates the `nba-predictor-api` web service (Docker, `Dockerfile`, free plan, `healthCheckPath: /health`).
2. Fill in the `sync: false` variables when prompted:
   - `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`: use the **read-only** token.
   - `CORS_ORIGINS`: leave it as a placeholder for now and set it in step 8.
3. After the first deploy, open `https://<service>.onrender.com/health` and check that `data_version` and `model_version` are set (see Verify below).

The container listens on `$PORT` (set by Render; defaults to 8000 elsewhere).

### 7. Deploy the frontend on Vercel

1. Create a new Vercel project from this repo and set **Root Directory** to `frontend`. `frontend/vercel.json` already sets `npm install`, `npm run build`, the `dist` output, and an SPA rewrite so deep links like `/game/:gameId` survive a refresh.
2. Add the environment variable `VITE_API_URL=https://<service>.onrender.com` (absolute URL, no trailing slash, no `/api` suffix).
3. Deploy. `VITE_API_URL` is inlined at build time, so **redeploy after changing it**.

### 8. Allow the Vercel origin on Render

Set `CORS_ORIGINS` on the Render service to your Vercel URL(s), comma-separated, for example:

```text
https://<app>.vercel.app,https://<custom-domain>
```

Saving env vars triggers a redeploy on Render. When `CORS_ORIGINS` is unset, only `http://localhost:5173` and `http://127.0.0.1:5173` are allowed.

### 9. Store the prediction log in Postgres (Neon)

This project uses Neon project **my-first-project** (`cold-cake-39949424`) in **aws-us-east-2** (Ohio), Postgres 18, with a production branch named `production` and a `dev` branch for local work.

#### Region

Neon is in Ohio (`aws-us-east-2`). This repo does not pin a Render region (`render.yaml` has no `region`, so a Blueprint service gets Render's default, Oregon). If the API is in Oregon and Neon is in Ohio, every log query crosses that distance. Put them in the same region: either recreate the Render service in Ohio or move the Neon project to Oregon. Check the service region in the Render dashboard.

Leave Neon scale-to-zero (suspend compute when idle) on the free tier. The API already retries connections that died while the database was asleep; waking it adds about half a second to the first query.

#### Connection strings (pooled vs direct)

Use the **pooled** URL (the hostname contains `-pooler`) for the running API and for GitHub Actions. Render and the workflows both open connections, and the pooler stops them from piling up on the free tier. The app keeps its own pool small (`DATABASE_POOL_MAX`, default `2`) and does not rely on session-level Postgres state, so it is safe with PgBouncer transaction mode.

Use the **direct** (non-pooler) URL only for migrations and schema DDL. Set it as `DATABASE_URL_UNPOOLED` when the app URL is pooled. The API uses that direct URL to create the `prediction_log` table and its indexes on startup; `scripts/migrate_prediction_log.py` uses it for schema setup too.

Do not commit connection strings or passwords. Copy them from the Neon dashboard or:

```text
neon connection-string production --pooled --project-id cold-cake-39949424
neon connection-string production --project-id cold-cake-39949424
```

1. In the Neon dashboard (or with the commands above), copy the **pooled** production connection string.
2. Set `DATABASE_URL` to that pooled string on the Render service and as a GitHub repository secret. Optionally set `DATABASE_URL_UNPOOLED` on Render to the direct production string. The API creates the `prediction_log` table and indexes on startup, and both workflows grade predictions from it.
3. Import the existing CSV once (safe to re-run; existing rows are skipped, `--truncate` re-imports). Point this script at the direct URL:

   ```powershell
   $env:DATABASE_URL_UNPOOLED = "<direct production connection string>"
   $env:DATABASE_URL = "<pooled production connection string>"
   py -3 scripts/migrate_prediction_log.py
   ```

Without `DATABASE_URL` (and without a local `DEV_DATABASE_URL`), the API keeps appending to `reports/prediction_log.csv`.

#### Local development (dev branch, not production)

Local runs must not write to the production branch by default. A `dev` branch already exists (`br-spring-violet-be5owez0`, created from `production`). To recreate it later:

```text
neon branches create --name dev --project-id cold-cake-39949424
```

Put the **pooled** dev-branch URL in `.env.local` (git-ignored) as `DEV_DATABASE_URL`, not `DATABASE_URL`. `neon init` writes `DATABASE_URL` and would point a laptop at production, so the API ignores a file-only `DATABASE_URL` unless you also set `ALLOW_PRODUCTION_DATABASE=1`.

```text
neon connection-string dev --pooled --project-id cold-cake-39949424
```

```text
# .env.local
DEV_DATABASE_URL=<pooled dev connection string>
# optional, for local migrations / schema DDL against the dev branch:
DATABASE_URL_UNPOOLED=<direct dev connection string>
```

A process-level `DATABASE_URL` (Render, GitHub Actions, or an explicit shell export) still wins. Unset `DEV_DATABASE_URL` and `DATABASE_URL` to go back to the CSV.

### 10. Keep the free instance awake

Create a monitor on [cron-job.org](https://cron-job.org) or [UptimeRobot](https://uptimerobot.com) that requests `https://<service>.onrender.com/health` every 10 minutes. Render's free tier sleeps after about 15 idle minutes, so this prevents cold starts. One service running all month (about 744 hours) fits in Render's 750 free hours per workspace; a second always-on free service would not. Don't use a GitHub Actions cron for this, because scheduled runs are often delayed.

After this, GitHub Actions keeps R2 fresh, and Render picks up new releases within `ARTIFACT_SYNC_MINUTES` without a redeploy.

### 11. Sync rosters from ESPN (monthly)

Rosters live in three Postgres tables next to `prediction_log` (same `DATABASE_URL`): `roster_players` (one row per ESPN athlete, with the NBA person id when it can be matched), `roster_team_state` (one fingerprint per team), and `roster_changes` (an audit log of adds, moves, and drops). `scripts/sync_espn_rosters.py` creates them on first run (`CREATE TABLE IF NOT EXISTS`).

How a run works:

1. For each of the 30 teams it requests ESPN's athlete-id listing for the team (about 2 KB).
2. It hashes the sorted ids. If the hash matches the stored fingerprint, the team is skipped.
3. For a team that changed, it fetches only the new players (one small request each), records players who show up on another team as moves, and marks players who left the league's rosters as off-roster. The first run seeds each team with a single roster request.

A quiet month costs 30 small requests and writes nothing. Re-running is safe. A team whose listing fails, or comes back with fewer than 8 players, is skipped and nobody is dropped. A team that fails partway through keeps its old fingerprint, so the next run retries it.

The API reads `roster_players` whenever `DATABASE_URL` is set and the tables have rows. Otherwise it falls back to `data/raw/players_raw.csv`. Each `POST /predict/team` response carries `roster` (`roster_source`, `roster_as_of_utc`, `roster_age_days`, `roster_is_stale`) plus top-level `roster_as_of_utc` and `roster_status`. The status is `stale` when either team was last checked more than `ROSTER_STALE_DAYS` (45) days ago, or when the CSV snapshot is in use.

**Run it by hand** (after a trade deadline or a busy signing week; monthly runs can miss moves for weeks):

```text
# against the dev branch (DEV_DATABASE_URL in .env.local)
python scripts/sync_espn_rosters.py --dry-run     # diff only, writes nothing
python scripts/sync_espn_rosters.py
python scripts/sync_espn_rosters.py --teams LAL,MIL
python scripts/sync_espn_rosters.py --refresh-details   # also refetch every player's jersey/position (~540 requests)
```

It prints one `ROSTER_SYNC_SUMMARY {...}` JSON line: teams checked, unchanged, changed, failed; players added, moved, removed, updated, mapped, unmapped; and ESPN calls by type. Exit code `1` means at least one team failed (rerun it), and `2` means no database is configured. Install `nba-api` alongside `requirements-serve.txt` so new players get matched to NBA person ids (the batch requirements already include it).

Tuning knobs (rarely needed): `ESPN_ROSTER_SLEEP_SECONDS` (`0.25`, pause between requests), `ESPN_ROSTER_TIMEOUT_SECONDS` (`10`), `ESPN_ROSTER_RETRIES` (`3`, exponential backoff on timeouts, 429, and 5xx), `ESPN_ROSTER_MIN_SIZE` (`8`), and `ESPN_ROSTER_SEASON` (defaults to the season in progress; 2026-27 is `2027`).

**Schedule it** (pick one):

- **GitHub Actions (free).** Add `.github/workflows/roster-sync.yml` from `roster-sync-workflow.yml` (kept outside the repo because the bot's token cannot write workflow files). It runs at `0 9 1 * *` (09:00 UTC on the 1st) and has a **Run workflow** button with an optional `refresh_details` checkbox. It uses the existing `DATABASE_URL` secret; `DATABASE_URL_UNPOOLED` is optional.
- **Render Cron Job (paid instance type; Render has no free cron).** In Render, choose **New**, then **Cron Job**, and pick this repo. Set the runtime to **Python 3**, the build command to `pip install -r requirements-serve.txt "nba-api>=1.1.10"`, the command to `python scripts/sync_espn_rosters.py`, and the schedule to `0 9 1 * *`. Add the same `DATABASE_URL` as the web service. This repo has no `render.yaml`, so set it up in the dashboard. **Trigger Run** runs it immediately.

### 12. Catch up on games (season backfill)

`games_raw.csv` and `player_game_logs_raw.csv` only grow when a pipeline run ingests results. The checked-in seed ends 2026-04-01, and no workflow has published newer games since. The every-3-hours `data-refresh.yml` ran the fast profile, which never ingested games, and republished the same April files each time. `model-retrain.yml` (weekly) ingests games but publishes data only when a new champion passes the promotion gate, and its ESPN fallback stopped 200 days back, which would have skipped April and May. Served form therefore stayed at April 2026: every team showed `REST_DAYS` 14 and last-10 averages from last season.

The fast profile now ingests ESPN results first, so nothing has to be done by hand. To publish right away instead of waiting for the next cron, open **Actions**, choose **Data refresh**, then **Run workflow** on `main` (it has no inputs). The first run scans from the latest stored game (2026-04-01 in the seed) to today: about 250 scoreboard requests plus one summary per new game, roughly 7 minutes. Later runs fetch only new games. Render picks the release up within `ARTIFACT_SYNC_MINUTES`.

To backfill a window by hand (same code path, safe to re-run, resumes after an interruption):

```text
python scripts/espn_ingest.py --start 2026-10-01 --end 2026-12-05
python scripts/build_features.py
python scripts/build_inference_features.py
python scripts/r2_sync.py publish --channel data --require-future-games   # needs the R2 write token
```

Rest days and form windows (`scripts/build_features.py`, `scripts/build_inference_features.py`):

- `REST_DAYS` is days since the team's previous game, capped at 14. A season opener, or a team's first game in the data, gets 14 ("fully rested"), not 150+ days or the old `999` placeholder. Upcoming games count from the previous scheduled game in the window when there is one, so the second game of a back-to-back is a back-to-back.
- `pts_last10` and the other rolling windows carry across the season boundary, as they always have in training, so the first games of a season still average the end of the previous one. Resetting at the opener would make early-season rows 1-to-3-game averages that the model never saw in training. For upcoming games the windows include the latest completed game.
- Inference rows carry `FEATURE_AS_OF_DATE` (the latest completed game in the data) and `TEAM_LAST_GAME_DATE`. `POST /predict/team` reports them as `game.feature_as_of_date`, `game.home_last_game_date`, and `game.away_last_game_date`.

The regenerated CSVs are not committed. R2 is the source of truth for data, and the checked-in copies are only the cold-start seed.

### 13. Team win-probability models (leak-free)

The team models score each game once. Before 2026-12, each team row was scored separately and the two results were renormalized. Those models also learned `GAME_ID` and `SEASON_ID`, which order games in time, and same-game identifiers such as `HOME`/`IS_AWAY`. Their reported holdout (log loss 0.659, Brier 0.233, accuracy 0.605, AUC 0.647) therefore did not measure real skill.

- **Rows and inputs** (`api/services/game_model.py`): one row per game from the home side's perspective, with target `HOME_WIN`.
  - Form uses the 15 rolling windows as home-minus-away differences (`pts_last10_diff`, `plus_minus_last10_diff`, ...).
  - Schedule is per side: `home_rest_days`, `away_rest_days`, back-to-backs, travel, time-zone shift, and fatigue.
  - Home court is the model's intercept, so there is no home-flag column.
  - The baseline uses 8 of these inputs (points, rebounds, assists, and margin over the last 10, plus each side's rest and back-to-back); the tree and automl models use all 25.
- **Leakage guard:**
  - `game_model.assert_leak_free` rejects any column on the denylist: ids, dates, box-score stats of the game itself, `WIN`, `HOME`/`IS_AWAY`, `INJURY_IMPACT` (its training values differ from serving values), venue-identifying columns, and coordinates.
  - It also rejects anything matching `ID`/`DATE`/`SEASON`/`ORDINAL`/`LAT`/`LON`/`YEAR` and anything not on the allowlist.
  - Training refuses to fit on a leaky column.
  - At startup the API logs `team model <name>: ... leakage guard passed` for each model, or refuses to load a leaky game model. It checks again on every request.
  - Legacy team-row models still load, with their identifier inputs neutralized, until a retrain publishes game models.
- **Split** (`scripts/game_training.py`): the split is by time.
  - The last `MODEL_HOLDOUT_DAYS` (270) days before the latest game are the holdout, which covers the current season and the end of the last one.
  - The last `MODEL_CALIBRATION_FRACTION` (15%) of the games before the holdout fit the calibrator (`MODEL_CALIBRATION_METHOD`, `platt` or `isotonic`).
  - The model is fit on everything earlier.
  - `MODEL_HOLDOUT_START=YYYY-MM-DD` pins the holdout start.
  - Preseason and All-Star games are excluded.
  - Each registry entry records the split and its `split_id`.
- **Serving:** `POST /predict/team` returns one calibrated `home_win_probability`, with `away_win_probability = 1 - home`.
  - `probability_report.probability_method` is `single_game_model`, or `normalized_team_models` for a legacy model. `probability_report.calibration` gives the calibration method and window.
  - Explanations list the game-model inputs. The away block mirrors the home block.
- **Promotion** (`scripts/model_promotion.py`): only leak-free game models trained on the same holdout as the baseline (same `split_id`) are compared.
  - A challenger becomes champion only if its score beats the baseline's by `PROMOTION_MIN_IMPROVEMENT`. Otherwise the baseline is champion.
  - Nothing is promoted if the baseline's holdout log loss does not beat always predicting the training home-win rate.
  - The previous champion's score is recorded under `previous_champion` but not compared, because it was measured on different games.
  - The score is 0.45 × holdout log loss + 0.30 × Brier + 0.15 × walk-forward log loss + 0.10 × walk-forward Brier, so lower is better.

## Environment variables

### API (Render / `Dockerfile`)

| Variable | Default in image / Blueprint | Purpose |
|----------|------------------------------|---------|
| `R2_ACCOUNT_ID` | required (secret) | Builds the endpoint `https://<id>.r2.cloudflarestorage.com` |
| `R2_ACCESS_KEY_ID` | required (secret) | Read-only token key |
| `R2_SECRET_ACCESS_KEY` | required (secret) | Read-only token secret |
| `R2_BUCKET` | required (secret) | Bucket name. Artifact sync is enabled only when the bucket, both keys, and an endpoint are all set |
| `R2_ENDPOINT_URL` | unset | Optional override for the endpoint derived from `R2_ACCOUNT_ID` |
| `ARTIFACT_SYNC_MINUTES` | `15` | How often the background task checks `latest.json` (minimum 1 minute) |
| `ARTIFACT_SYNC_SECONDS` | unset | Takes precedence over minutes; mainly for testing |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowlist. Set it to the Vercel URL(s) |
| `SERVE_PROFILE` | `web` | `web` = slim serving profile; `full` is the code default |
| `STRICT_STARTUP_CHECKS` | `1` | Fail startup when required artifacts or models are missing |
| `LOAD_PLAYER_MODEL` | `1` | Load `player_projection_model.pkl`. With `0`, projections use a role-weighted last-10 form heuristic |
| `REFRESH_SCHEDULE_ON_STARTUP` | `0` in the image (`1` in code) | Local-only schedule scrape. Ignored when R2 is configured |
| `STARTUP_SCHEDULE_DAYS` | `14` | Days ahead for that local scrape |
| `DEFAULT_TEAM_MODEL` | champion if present | Override the default team model (`champion`, `tree`, `baseline`) |
| `AVAILABILITY_STALE_HOURS` | `12` | Injury-report staleness threshold |
| `STANDINGS_PROVIDER`, `STANDINGS_TTL_SECONDS` | `espn`, `600` | `GET /standings` upstream and cache |
| `LIVE_SCORES_PROVIDER`, `LIVE_SCORES_TTL_SECONDS` | `espn`, `120` | `GET /games/live` upstream and cache |
| `LIVE_BOX_TTL_SECONDS`, `ESPN_TIMEOUT_SECONDS` | `45`, `10` | Live box-score cache and ESPN request timeout |
| `DATABASE_URL` | unset (secret) | Pooled Neon URL for the prediction log (hostname contains `-pooler`). Unset means `reports/prediction_log.csv` unless local `DEV_DATABASE_URL` is set |
| `DATABASE_URL_UNPOOLED` | unset (secret) | Direct (non-pooler) Neon URL used only for schema DDL. Falls back to `DATABASE_URL` |
| `DEV_DATABASE_URL` | unset (`.env.local` only) | Pooled URL for the Neon `dev` branch. Used by local runs when process `DATABASE_URL` is unset |
| `ALLOW_PRODUCTION_DATABASE` | unset | `1` lets a file-based `DATABASE_URL` (for example from `neon init`) be used locally. Leave unset so laptops do not write to production |
| `DATABASE_POOL_MAX` | `2` | On-process Postgres pool size. Keep this small; Neon PgBouncer already multiplexes |
| `PREDICTION_LOG_DB_CACHE_SECONDS` | `60` | How long the API caches the filtered log it reads back for confidence calibration |
| `ROSTER_STALE_DAYS` | `45` | Roster age (days since either team's last ESPN check) after which responses report `roster_status: stale` |
| `ROSTER_CACHE_SECONDS` | `600` | How long the API caches `roster_players` in memory |
| `PORT` | set by Render | Listen port (falls back to 8000) |
| `ADMIN_API_TOKEN` | unset (secret) | Unlocks diagnostics (`/health` details, `/features`, `/monitoring`, `/prediction-quality`, `/pipeline-status`, `/sample-features`) for callers sending `X-Admin-Token: <token>`, and exempts them from the predict rate limit. Set the same value in the Streamlit ops app secrets. On `SERVE_PROFILE=web` these routes return 404 without it |
| `DIAGNOSTICS_PUBLIC` | unset | `1` reopens the diagnostics routes to everyone (not recommended in production) |
| `API_DOCS_ENABLED` | unset (off on `web`, on otherwise) | `1` serves `/docs`, `/redoc` and `/openapi.json` on the web profile |
| `PREDICT_RATE_LIMIT_PER_MINUTE` | `30` | Per-client (`CF-Connecting-IP`) limit on `/predict*`; `0` disables. In-process only, so add a Cloudflare rate-limit rule for a shared limit |
| `PLAYER_PROJECTION_TIMEOUT_SECONDS` | `15` | Time budget for player projections in `POST /predict/team`. Past it the response carries `projection_status: pending` and the result is cached when it finishes |
| `PLAYER_PROJECTION_CACHE_SECONDS`, `PLAYER_PROJECTION_WORKERS` | `900`, `2` | Projection result cache TTL (also keyed on artifact versions) and worker threads |
| `HEADLINES_TIMEOUT_SECONDS`, `HEADLINES_CACHE_SECONDS` | `7`, `900` | Budget and cache for the Google News headlines in `POST /predict/team` |

### CI (GitHub Actions)

| Variable | Where | Purpose |
|----------|-------|---------|
| `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` | Repo secrets (read-write token) | Pull and publish in both workflows |
| `PIPELINE_MODE=once`, `PIPELINE_PROFILE=fast` | Set in `data-refresh.yml` | Fast pipeline: ESPN results, feature rebuild, schedule, availability, inference features, reports |
| `PIPELINE_FAST_INGEST` | default `1` | `0` drops the ESPN results step and the feature rebuild from the fast profile |
| `PIPELINE_FAST_INGEST_TIME_BUDGET_SECONDS` | default `900` | The fast profile's ESPN results step stops between chunks after this long; the next run continues |
| `PIPELINE_PROFILE=full`, `PIPELINE_FORCE_RETRAIN=1` | Set in `model-retrain.yml` | Full ingest, feature build, retrain, promotion |
| `PIPELINE_SKIP_HEAVY_TRAIN` | `skip_heavy_train` dispatch input | `1` skips the player model and automl challenger |
| `REQUIRE_FRESH_GAMES` | `require_fresh_games` dispatch input (always on for cron) | Block publishing unless games came from `nba_api` or `espn_fallback` this run and the latest `GAME_DATE` is within 3 days |
| `DATABASE_URL` | Repo secret (optional) | Pooled Neon URL; quality reports grade the Postgres prediction log. Empty falls back to the CSV |
| `NBA_API_PROXY` | Repo secret (optional) | Residential proxy URL for stats.nba.com. Without it, blocked runs use the ESPN fallback |
| `ESPN_INGEST_MAX_DAYS` | default `400` | Maximum days the ESPN ingest scans back from today (covers an offseason gap) |
| `ESPN_INGEST_CHUNK_DAYS` | default `7` | Days fetched between CSV writes |
| `PROMOTION_MIN_IMPROVEMENT` | default `0.005` | How much a challenger's score must beat the baseline's on the same holdout (lower is better). The workflow gate also applies it against the incumbent snapshot |
| `MODEL_HOLDOUT_DAYS`, `MODEL_HOLDOUT_START` | default `270`, unset | Time-based holdout for the team models (see section 13) |
| `MODEL_CALIBRATION_FRACTION`, `MODEL_CALIBRATION_METHOD` | default `0.15`, `platt` | Calibration window before the holdout, and the calibrator (`platt` or `isotonic`) |

### Frontend (Vercel)

| Variable | Value | Notes |
|----------|-------|-------|
| `VITE_API_URL` | `https://<service>.onrender.com` | Build-time; redeploy after changing it. Locally `/api` (see `frontend/.env.example`) |

## Scheduled jobs

Both workflows share the `r2-artifacts` concurrency group, so they never publish at the same time. Both can also be run manually from the Actions tab.

- **`data-refresh.yml`** (`0 */3 * * *`): `pull --channel all`, then the fast pipeline, then `publish --channel data --require-future-games`. The fast pipeline starts with ESPN results since the latest stored game and a rebuild of `games_with_features.csv`, so team form follows the season between retrains. If the scrape produced no game dated today or later, the publish is skipped with a notice and R2 is left unchanged.
- **Roster sync** (`0 9 1 * *`, monthly): `python scripts/sync_espn_rosters.py`, from GitHub Actions or a Render Cron Job. See setup step 11. This one is not in the repo's workflows yet.
- **`model-retrain.yml`** (`0 8 * * 1`, Monday 08:00 UTC): `pull --channel all`, a snapshot of the incumbent champion meta, the full pipeline with forced retrain, then the promotion gate. The gate requires that:
  - retrain was triggered,
  - `build_features`, `train_baseline`, `train_tree_model`, and `promote_champion_model` succeeded,
  - games came from `nba_api` or the ESPN fallback (not the cache) and the latest game is within 3 days (when `REQUIRE_FRESH_GAMES=1`; dispatch with `require_fresh_games=false` in the offseason),
  - the champion was promoted and trained in this run,
  - its score beats the incumbent's by `PROMOTION_MIN_IMPROVEMENT`.

  Only then does it run `publish --channel models --metadata ...` followed by `publish --channel data --require-future-games`. The gate result is written to the job summary, and logs are uploaded as the `retrain-logs` artifact.

## Verify

```powershell
curl -H "X-Admin-Token: $env:ADMIN_API_TOKEN" https://<service>.onrender.com/health
py -3 scripts/r2_sync.py status   # with R2 env vars set
```

Without the token, `/health` on the web profile only returns `{"status": "ok"}` (enough for uptime monitors and Render's health check). With it, check:

- `artifact_sync_enabled: true`
- `data_version` and `model_version` match `version` in `data/latest.json` and `models/latest.json` (from `status`)
- `last_sync_utc` is recent (within `ARTIFACT_SYNC_MINUTES`)
- `last_sync_error` is `null`
- `team_models_loaded` and `player_projection_model_loaded` are true
- `pipeline_last_status` comes from the synced `pipeline_status_latest.json`
- `prediction_log_backend` is `postgres` and `prediction_log_ready` is true (once a database URL is set)

If a sync fails, the API logs a warning, sets `last_sync_error`, and keeps serving the files it already has.

## Rollback

Rolling back rewrites `{channel}/latest.json` to point at an older stored release. Nothing is re-uploaded. Run it locally with the read-write credentials:

```powershell
py -3 scripts/r2_sync.py releases --channel models          # oldest first
py -3 scripts/r2_sync.py rollback --channel models --version m-20261130T080000Z
py -3 scripts/r2_sync.py status
```

The same commands work with `--channel data`. Render picks up the change on its next sync, which reloads models if the model version changed. To force it immediately, restart the service.

Only the newest 5 releases (plus the current one) are kept. The next scheduled publish creates a new release and moves `latest.json` forward again, so after rolling back data, disable `data-refresh.yml` in the Actions tab if you need the rollback to stick.

## Local development (unchanged)

With no `R2_*` variables in the shell environment, the API behaves as before: it runs startup checks, then (with `REFRESH_SCHEDULE_ON_STARTUP=1`, the code default) scrapes the upcoming schedule and rebuilds inference features. The API does not read `.env`; only `r2_sync.py` does.

```powershell
# Terminal 1: API (from the repo root)
py -3 -m uvicorn api.main:app --reload --host 127.0.0.1 --port 8000

# Terminal 2: UI
cd frontend
copy .env.example .env   # VITE_API_URL=/api
npm install
npm run dev              # http://127.0.0.1:5173 (strictPort)
```

The Vite dev server binds `127.0.0.1:5173` and proxies `/api` to `http://127.0.0.1:8000` (`frontend/vite.config.ts`), so no CORS setup is needed locally.

Docker Compose (`docker compose up --build api streamlit`) mounts the repo into the containers and runs the same local mode.

To test the R2 path locally, set the `R2_*` vars in the shell (the read-only token is enough) and start uvicorn. It will pull both channels into the repo tree and overwrite your local data and model files with the R2 versions.

## Known limitations

- **stats.nba.com blocks GitHub-hosted runners.** When it's unreachable, `get_data` fills `games_raw.csv` and `player_game_logs_raw.csv` from ESPN's public box scores (`scripts/espn_ingest.py`) in the same columns, so the weekly retrain still trains on current games. The source used (`nba_api`, `espn_fallback` or `cache`) is recorded under `data_sources` in `pipeline_status_latest.json`. Remaining gaps:
  - **Unmatched players:** about 9% of ESPN player rows don't map to an NBA player id, mostly rookies, because `players_raw.csv` can't refresh from stats.nba.com. They are skipped and counted in the run log.
  - **Slow first run:** the first fallback run after a long gap scans up to `ESPN_INGEST_MAX_DAYS` days (about 13 minutes for 200 days). Weekly runs take a minute or two.
  - **Proxy option:** set the `NBA_API_PROXY` secret to a residential proxy URL to use stats.nba.com directly from CI.

  If you prefer to retrain locally instead, run the pipeline and publish from your machine:

  ```powershell
  $env:PIPELINE_MODE = "once"; $env:PIPELINE_PROFILE = "full"; $env:PIPELINE_FORCE_RETRAIN = "1"
  py -3 scripts/update_pipeline.py
  py -3 scripts/r2_sync.py publish --channel models
  py -3 scripts/r2_sync.py publish --channel data --require-future-games
  ```

  A local publish skips the CI promotion gate, so check `models/champion_team_model_meta.json` (`promoted`, `score`) before publishing.
- **Render free tier sleeps** after about 15 minutes idle. The keep-alive monitor in setup step 10 prevents this. A cold start can still happen after a deploy or a platform restart (container boot plus the R2 pull).
- **Prediction log persistence needs a database URL.** With `DATABASE_URL` set to Neon's pooled string (setup step 9), predictions go to Postgres and survive restarts. Without it, the API falls back to `reports/prediction_log.csv` on the container filesystem, which is lost on every restart. Local runs should use `DEV_DATABASE_URL` against the Neon `dev` branch, not production.
- **`models/registry/index.json` has Windows backslash paths** (for example `models/registry\\automl_challenger_...json`) in entries written on Windows. The registry is not published to R2, so CI retrains start from the git copy. On Linux runners, `model_promotion.py` can't find those paths, so it silently skips those candidates.
- **Calibration is not re-run during retrain.** `tree_probability_calibration.json` comes from `scripts/calibrate_tree_temperature.py`, which is not a retrain step, so a newly published tree model ships with the previous temperature. Re-run it locally and publish models if needed.
- **Streamlit ops still uses `API_URL`.** It is not wired into the R2 flow; point it at the Render URL.

## Streamlit ops (optional)

On [share.streamlit.io](https://share.streamlit.io), set the main file to `streamlit_app.py` and the requirements to `requirements-streamlit.txt`. Then set `API_URL = "https://<service>.onrender.com"` in the app secrets (or as an env var; the sidebar can also override it). Monitoring, pipeline status, smoke tests, and calibration live here, not in the React app.

## Serve bundle (alternative to R2)

`py -3 scripts/export_serve_bundle.py --output serve_bundle` copies `MODEL_FILES`, `DATA_FILES`, and `CONFIG_FILES` (plus optional report CSVs) into a standalone tree with a `serve_bundle_manifest.json`. It is useful for inspecting what the API needs, or for baking artifacts into the image (see the commented `COPY serve_bundle/ /app/` line in `Dockerfile`). It is not the production path: a baked image goes stale until you rebuild it.

## File map

| File | Role |
|------|------|
| `scripts/artifact_manifest.py` | `DATA_FILES` / `MODEL_FILES` / `CONFIG_FILES` channel lists |
| `scripts/r2_sync.py` | `publish` / `pull` / `status` / `releases` / `rollback` CLI |
| `api/services/artifact_sync.py` | Startup sync and background loop in the API |
| `api/main.py` | FastAPI app, lifespan, `/health` versions, `CORS_ORIGINS` |
| `api/services/prediction_store.py` | Prediction log in Postgres (pooled `DATABASE_URL` / local `DEV_DATABASE_URL`) or CSV |
| `scripts/migrate_prediction_log.py` | One-time CSV to Postgres import |
| `scripts/espn_ingest.py` | ESPN box-score fallback for game and player logs |
| `Dockerfile` | Slim API image (no torch / nba_api) |
| `Dockerfile.train` | Full training / pipeline / Streamlit image (docker-compose only) |
| `render.yaml` | Render Blueprint |
| `requirements-serve.txt` | API deps (includes boto3) |
| `requirements-batch.txt` | CI pipeline deps (serve + nba-api, lightgbm, ...) |
| `.github/workflows/data-refresh.yml` | 3-hourly data channel publish |
| `.github/workflows/model-retrain.yml` | Weekly retrain + gated models publish |
| `frontend/vercel.json` | Vercel build and SPA rewrite |
| `frontend/.env.example` | `VITE_API_URL` local vs production |
| `scripts/export_serve_bundle.py` | Optional standalone artifact tree |
| `streamlit_app.py` | Ops UI |
