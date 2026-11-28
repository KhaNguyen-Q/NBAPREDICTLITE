# Court Line (public React UI)

Vite + React + TypeScript front end for the NBA prediction slate. Talks to the shared FastAPI (`api/main.py`). Monitoring, pipeline status, smoke tests, and calibration stay in Streamlit (`streamlit_app.py`).

## Setup

```bash
cd frontend
cp .env.example .env
npm install
```

`VITE_API_URL` should point at the FastAPI base (no trailing slash):

```text
VITE_API_URL=http://127.0.0.1:8000
```

## Run locally

Terminal 1 — API (repo root):

```bash
uvicorn api.main:app --reload --host 127.0.0.1 --port 8000
```

Terminal 2 — UI:

```bash
cd frontend
npm run dev
```

Open http://localhost:5173. The API must allow the Vite origin via `CORS_ORIGINS` (defaults include `http://localhost:5173` and `http://127.0.0.1:5173`).

## Routes

| Path | Purpose |
|------|---------|
| `/` | Upcoming slate (`GET /upcoming-games`) |
| `/game/:gameId?home=&away=&model=` | Prediction detail (`POST /predict/team`) |

Default model is **champion** (override with tree / baseline in the UI).

## Build

```bash
npm run build
npm run preview
```

For Vercel, set `VITE_API_URL` to the public Render (or other) API URL at build time.
