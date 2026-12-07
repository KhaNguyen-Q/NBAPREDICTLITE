# Court Oracle UI

Vite + React + TypeScript front end for the public Court Oracle slate. It talks to the FastAPI service in `api/`. Monitoring, pipeline status and calibration stay in the optional Streamlit ops app (`streamlit_app.py`) and the diagnostic API routes.

For architecture, screenshots, model notes and full local setup, see the [repository README](../README.md).

## Setup

```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

`VITE_API_URL` is the FastAPI base (no trailing slash). The default `/api` is proxied to `http://127.0.0.1:8000` by `vite.config.ts`, so local dev does not need CORS. In production, set `VITE_API_URL` in the Vercel project to the absolute Render URL (for example `https://nbapredictlite.onrender.com`) and redeploy; Vite inlines it at build time.

Optional: `VITE_SNAPSHOT_URL` points at the public-data-worker so the schedule can load from a cached snapshot first. Production sets it in `.env.production`.
