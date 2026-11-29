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

Use **two terminals**. The API must be started from the **repo root** (`NBA_PROJECT`), not from `frontend/` — otherwise you get `ModuleNotFoundError: No module named 'api'`.

Terminal 1 — API:

```bash
cd C:\Users\nguye\Desktop\NBA_PROJECT
py -3 -m uvicorn api.main:app --reload --host 127.0.0.1 --port 8000
```

Terminal 2 — UI:

```bash
cd C:\Users\nguye\Desktop\NBA_PROJECT\frontend
npm run dev
```

Open **http://127.0.0.1:5173** (Vite is bound to IPv4 only with `--strictPort` so a second `npm run dev` fails instead of splitting hosts).

If `/api` returns 404, kill leftover Vite processes and restart once:

```bash
# Windows
netstat -ano | findstr :5173
```

With `VITE_API_URL=/api`, requests go through the Vite proxy to `:8000`. Absolute `VITE_API_URL=http://127.0.0.1:8000` talks to FastAPI directly (needs `CORS_ORIGINS`).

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
