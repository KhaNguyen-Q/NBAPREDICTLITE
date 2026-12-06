"""Prediction log storage: hosted Postgres when a database URL is set, else reports/prediction_log.csv.

psycopg2 is imported lazily so local CSV-only development does not need it installed.

App traffic should use Neon's pooled connection string (the host contains `-pooler`).
The pool is kept small and the SQL is transaction-mode safe (no session-level SET,
prepared statements, or other state that would break PgBouncer). Schema DDL can
use DATABASE_URL_UNPOOLED (the direct Neon URL) when set.

Local file config prefers DEV_DATABASE_URL so `neon init` writing DATABASE_URL
into .env.local cannot silently point a laptop at the production branch.
"""
from __future__ import annotations

import csv
import os
import threading
import time
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd

CSV_PATH = os.path.join("reports", "prediction_log.csv")
TABLE_NAME = "prediction_log"

# Order matches the CSV header; types are the Postgres column types.
COLUMNS: List[Tuple[str, str]] = [
    ("predicted_at_utc", "TIMESTAMPTZ NOT NULL"),
    ("game_id", "TEXT"),
    ("game_date", "TEXT"),
    ("model", "TEXT"),
    ("home_team_id", "BIGINT"),
    ("away_team_id", "BIGINT"),
    ("home_win_probability", "DOUBLE PRECISION"),
    ("away_win_probability", "DOUBLE PRECISION"),
    ("availability_rows", "INTEGER"),
    ("availability_age_hours", "DOUBLE PRECISION"),
    ("availability_is_stale", "BOOLEAN"),
    ("availability_is_empty", "BOOLEAN"),
]
HEADERS = [name for name, _ in COLUMNS]

# Used by /predict/team calibration, the grading report, and ESPN game-id matching.
INDEX_STATEMENTS: List[str] = [
    f"CREATE INDEX IF NOT EXISTS {TABLE_NAME}_game_id_idx ON {TABLE_NAME} (game_id)",
    f"CREATE INDEX IF NOT EXISTS {TABLE_NAME}_model_game_id_idx ON {TABLE_NAME} (LOWER(model), game_id)",
    f"CREATE INDEX IF NOT EXISTS {TABLE_NAME}_predicted_at_utc_idx ON {TABLE_NAME} (predicted_at_utc)",
    f"CREATE INDEX IF NOT EXISTS {TABLE_NAME}_game_date_idx ON {TABLE_NAME} (game_date)",
]

# Small on-process pool: Neon PgBouncer already multiplexes. Keep this low.
_POOL_MIN = 1
_POOL_MAX = int(os.environ.get("DATABASE_POOL_MAX", "2"))
_CONNECT_TIMEOUT_SECONDS = int(os.environ.get("DATABASE_CONNECT_TIMEOUT", "10"))
_CONNECT_BACKOFF_SECONDS = 30.0

_lock = threading.Lock()
# getconn() raises instead of blocking when the pool is exhausted, so callers wait on a slot here.
_slots = threading.BoundedSemaphore(_POOL_MAX)
_pool = None
_connect_retry_at = 0.0
_connect_error = ""
_pool_dsn: Optional[str] = None
_schema_ready = False
_last_error: Optional[str] = None


_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_ENV_FILE_KEYS = (
    "DEV_DATABASE_URL",
    "DATABASE_URL",
    "DATABASE_URL_UNPOOLED",
    "ALLOW_PRODUCTION_DATABASE",
)


def _strip_dsn(raw: Optional[str]) -> str:
    return (raw or "").strip().strip('"').strip("'")


def _normalize_dsn(raw: Optional[str]) -> Optional[str]:
    value = _strip_dsn(raw)
    if not value:
        return None
    if value.startswith("postgres://"):
        value = "postgresql://" + value[len("postgres://"):]
    return value


def _truthy(value: Optional[str]) -> bool:
    return _strip_dsn(value).lower() in {"1", "true", "yes", "on"}


def is_pooled_url(url: Optional[str]) -> bool:
    """True when the URL uses Neon's PgBouncer pooler hostname (`-pooler.`)."""
    return "-pooler." in (url or "").lower()


def is_neon_url(url: Optional[str]) -> bool:
    return "neon.tech" in (url or "").lower()


def _process_env(name: str) -> str:
    return _strip_dsn(os.environ.get(name))


def _env_file_values() -> Dict[str, str]:
    """Merge repo-root .env then .env.local (local wins). Only the keys we own are kept."""
    merged: Dict[str, str] = {}
    try:
        from dotenv import dotenv_values
    except ImportError:
        return merged
    for name in (".env", ".env.local"):
        path = os.path.join(_REPO_ROOT, name)
        if not os.path.exists(path):
            continue
        values = dotenv_values(path)
        for key in _ENV_FILE_KEYS:
            value = _strip_dsn(values.get(key) if values else None)
            if value:
                merged[key] = value
    return merged


def _database_url_from_env_files() -> str:
    """Backward-compatible helper used in older comments/tests: local DEV url only."""
    return database_url() or ""


def database_url() -> Optional[str]:
    """Connection string for app traffic (reads and inserts).

    Process `DATABASE_URL` always wins (Render, GitHub Actions, an explicit shell export).
    From `.env.local` / `.env`, only `DEV_DATABASE_URL` is used, unless
    `ALLOW_PRODUCTION_DATABASE` is truthy, in which case a file `DATABASE_URL` is
    allowed. Unset means the CSV fallback.
    """
    explicit = _normalize_dsn(_process_env("DATABASE_URL"))
    if explicit:
        return explicit
    files = _env_file_values()
    dev = _normalize_dsn(files.get("DEV_DATABASE_URL"))
    if dev:
        return dev
    allow = _truthy(_process_env("ALLOW_PRODUCTION_DATABASE")) or _truthy(
        files.get("ALLOW_PRODUCTION_DATABASE")
    )
    if allow:
        return _normalize_dsn(files.get("DATABASE_URL"))
    return None


def database_url_unpooled() -> Optional[str]:
    """Direct (non-pooler) URL for schema DDL when set, otherwise the app URL."""
    explicit = _normalize_dsn(_process_env("DATABASE_URL_UNPOOLED"))
    if explicit:
        return explicit
    files = _env_file_values()
    file_unpooled = _normalize_dsn(files.get("DATABASE_URL_UNPOOLED"))
    if file_unpooled and (database_url() is not None):
        # Only honor a file unpooled URL when we are actually using Postgres.
        return file_unpooled
    return database_url()


def backend() -> str:
    return "postgres" if database_url() else "csv"


def status() -> Dict[str, object]:
    active = backend()
    return {
        "prediction_log_backend": active,
        "prediction_log_ready": True if active == "csv" else _schema_ready,
        "prediction_log_last_error": None if active == "csv" else _last_error,
    }


def _record_error(action: str, exc: BaseException) -> None:
    global _last_error
    _last_error = f"{action}: {type(exc).__name__}: {exc}".strip()
    print(f"Warning: prediction_store {action} failed: {exc}", flush=True)


def _warn_if_unpooled_app_url(dsn: str) -> None:
    if is_neon_url(dsn) and not is_pooled_url(dsn):
        print(
            "Warning: DATABASE_URL looks like a Neon direct (non-pooler) host. "
            "Use the pooled connection string (hostname contains -pooler) for "
            "Render and GitHub Actions.",
            flush=True,
        )


def _connect_kwargs(dsn: str) -> dict:
    return {
        "dsn": dsn,
        "connect_timeout": _CONNECT_TIMEOUT_SECONDS,
        "application_name": "nba-predictor",
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 3,
    }


def _get_pool():
    global _pool, _pool_dsn, _schema_ready, _connect_retry_at, _connect_error
    dsn = database_url()
    with _lock:
        if _pool is not None and _pool_dsn == dsn:
            return _pool
        if _pool is not None:
            _pool.closeall()
            _pool = None
            _schema_ready = False
        if time.monotonic() < _connect_retry_at:
            raise RuntimeError(
                f"database unreachable, retrying in <{_CONNECT_BACKOFF_SECONDS:.0f}s: {_connect_error}"
            )
        from psycopg2.pool import ThreadedConnectionPool

        try:
            _pool = ThreadedConnectionPool(_POOL_MIN, _POOL_MAX, **_connect_kwargs(dsn))
        except Exception as exc:
            # Without a backoff every request would wait out connect_timeout while the DB is down.
            _connect_retry_at = time.monotonic() + _CONNECT_BACKOFF_SECONDS
            _connect_error = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
            raise
        _pool_dsn = dsn
        return _pool


def _run_on_connection(conn, fn):
    with conn:
        with conn.cursor() as cur:
            return fn(cur)


def _run(fn):
    """Run fn(cursor) in a transaction; dead pooled connections are discarded and the call retried."""
    import psycopg2

    pool = _get_pool()
    # Every idle connection can be dead at once (e.g. after Neon suspends), so allow one retry per slot.
    attempts = _POOL_MAX + 1
    for attempt in range(attempts):
        with _slots:
            conn = pool.getconn()
            broken = False
            try:
                return _run_on_connection(conn, fn)
            except (psycopg2.OperationalError, psycopg2.InterfaceError):
                broken = True
                if attempt == attempts - 1:
                    raise
            finally:
                try:
                    pool.putconn(conn, close=broken or bool(conn.closed))
                except Exception:
                    pass


def _run_ddl(fn):
    """Run fn(cursor) for schema changes. Uses DATABASE_URL_UNPOOLED when it differs from the app URL."""
    import psycopg2

    dsn = database_url_unpooled()
    app_dsn = database_url()
    if not dsn or dsn == app_dsn:
        return _run(fn)

    last_exc: Optional[BaseException] = None
    for attempt in range(2):
        conn = None
        try:
            conn = psycopg2.connect(**_connect_kwargs(dsn))
            return _run_on_connection(conn, fn)
        except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
            last_exc = exc
            if attempt == 1:
                raise
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("database DDL connection failed")


def _ensure_schema() -> None:
    global _schema_ready, _last_error
    if _schema_ready:
        return
    column_sql = ",\n    ".join(f"{name} {sql_type}" for name, sql_type in COLUMNS)

    def create(cur):
        cur.execute(
            f"CREATE TABLE IF NOT EXISTS {TABLE_NAME} (\n"
            f"    id BIGSERIAL PRIMARY KEY,\n"
            f"    {column_sql},\n"
            f"    created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n"
            f")"
        )
        for statement in INDEX_STATEMENTS:
            cur.execute(statement)

    _run_ddl(create)
    _schema_ready = True
    _last_error = None


def init_store() -> str:
    """Create the Postgres table when a database URL is set. Never raises; returns the active backend."""
    active = backend()
    if active == "postgres":
        try:
            dsn = database_url() or ""
            _warn_if_unpooled_app_url(dsn)
            _ensure_schema()
            print(f"Prediction log: postgres table {TABLE_NAME} ready", flush=True)
        except Exception as exc:
            _record_error("init", exc)
    return active


def _to_bool(value) -> Optional[bool]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "1", "yes"}:
            return True
        if text in {"false", "0", "no"}:
            return False
        return None
    return bool(value)


def _to_number(value, cast):
    if value is None or value == "":
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    try:
        return cast(value)
    except (TypeError, ValueError):
        return None


def _to_text(value) -> Optional[str]:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def to_db_values(row: Dict[str, object]) -> Tuple:
    return (
        row.get("predicted_at_utc") or datetime.now(timezone.utc).isoformat(),
        _to_text(row.get("game_id")),
        _to_text(row.get("game_date")),
        _to_text(row.get("model")),
        _to_number(row.get("home_team_id"), lambda v: int(float(v))),
        _to_number(row.get("away_team_id"), lambda v: int(float(v))),
        _to_number(row.get("home_win_probability"), float),
        _to_number(row.get("away_win_probability"), float),
        _to_number(row.get("availability_rows"), lambda v: int(float(v))),
        _to_number(row.get("availability_age_hours"), float),
        _to_bool(row.get("availability_is_stale")),
        _to_bool(row.get("availability_is_empty")),
    )


INSERT_SQL = (
    f"INSERT INTO {TABLE_NAME} ({', '.join(HEADERS)}) "
    f"VALUES ({', '.join(['%s'] * len(HEADERS))})"
)


def _append_csv(row: Dict[str, object]) -> None:
    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    needs_header = not os.path.exists(CSV_PATH)
    with open(CSV_PATH, "a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=HEADERS)
        if needs_header:
            writer.writeheader()
        writer.writerow({k: row.get(k) for k in HEADERS})


def append_prediction(row: Dict[str, object]) -> bool:
    """Log one prediction. Postgres errors are logged and swallowed so /predict/team never fails on them."""
    if backend() == "csv":
        _append_csv(row)
        return True
    try:
        _ensure_schema()
        values = to_db_values(row)
        _run(lambda cur: cur.execute(INSERT_SQL, values))
        return True
    except Exception as exc:
        _record_error("append", exc)
        return False


def _format_timestamp(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


def _validate_columns(columns: Optional[Sequence[str]]) -> List[str]:
    cols = list(columns) if columns is not None else list(HEADERS)
    unknown = [name for name in cols if name not in HEADERS]
    if unknown:
        raise ValueError(f"unknown prediction_log columns: {unknown}")
    if not cols:
        raise ValueError("at least one prediction_log column is required")
    return cols


def build_prediction_log_select(
    columns: Optional[Sequence[str]] = None,
    *,
    model: Optional[str] = None,
    game_ids: Optional[Iterable[object]] = None,
    since_utc=None,
    until_utc=None,
    game_date_from: Optional[str] = None,
    game_date_to: Optional[str] = None,
    limit: Optional[int] = None,
) -> Tuple[str, list]:
    """Build a parameterized SELECT for the prediction log. Safe to unit-test without a database."""
    cols = _validate_columns(columns)
    sql = f"SELECT {', '.join(cols)} FROM {TABLE_NAME}"
    clauses: List[str] = []
    params: list = []
    if model is not None:
        clauses.append("LOWER(model) = LOWER(%s)")
        params.append(str(model))
    if game_ids is not None:
        params.append([str(game_id) for game_id in game_ids])
        clauses.append("game_id = ANY(%s)")
    if since_utc is not None:
        clauses.append("predicted_at_utc >= %s")
        params.append(since_utc)
    if until_utc is not None:
        clauses.append("predicted_at_utc < %s")
        params.append(until_utc)
    if game_date_from is not None:
        clauses.append("game_date >= %s")
        params.append(str(game_date_from))
    if game_date_to is not None:
        clauses.append("game_date <= %s")
        params.append(str(game_date_to))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id"
    if limit is not None:
        sql += " LIMIT %s"
        params.append(int(limit))
    return sql, params


def _as_utc_timestamp(value):
    ts = pd.to_datetime(value, errors="coerce", utc=True)
    if pd.isna(ts):
        return pd.NaT
    return ts


def filter_prediction_log_df(
    df: pd.DataFrame,
    *,
    model: Optional[str] = None,
    game_ids: Optional[Iterable[object]] = None,
    since_utc=None,
    until_utc=None,
    game_date_from: Optional[str] = None,
    game_date_to: Optional[str] = None,
    columns: Optional[Sequence[str]] = None,
    limit: Optional[int] = None,
) -> pd.DataFrame:
    """Apply the same filters as build_prediction_log_select to a DataFrame (CSV path)."""
    if df.empty:
        out = df
    else:
        out = df
        if model is not None and "model" in out.columns:
            out = out[out["model"].astype(str).str.lower() == str(model).lower()]
        if game_ids is not None and "game_id" in out.columns:
            wanted = {str(game_id) for game_id in game_ids}
            out = out[out["game_id"].astype(str).isin(wanted)]
        if since_utc is not None and "predicted_at_utc" in out.columns:
            start = _as_utc_timestamp(since_utc)
            stamps = pd.to_datetime(out["predicted_at_utc"], errors="coerce", utc=True)
            out = out[stamps >= start]
        if until_utc is not None and "predicted_at_utc" in out.columns:
            end = _as_utc_timestamp(until_utc)
            stamps = pd.to_datetime(out["predicted_at_utc"], errors="coerce", utc=True)
            out = out[stamps < end]
        if game_date_from is not None and "game_date" in out.columns:
            out = out[out["game_date"].astype(str) >= str(game_date_from)]
        if game_date_to is not None and "game_date" in out.columns:
            out = out[out["game_date"].astype(str) <= str(game_date_to)]
        if limit is not None:
            out = out.head(int(limit))
    if columns is not None:
        cols = _validate_columns(columns)
        present = [name for name in cols if name in out.columns]
        out = out[present] if present else pd.DataFrame(columns=cols)
    return out.reset_index(drop=True) if hasattr(out, "reset_index") else out


def load_prediction_log_df(
    columns: Optional[Sequence[str]] = None,
    *,
    model: Optional[str] = None,
    game_ids: Optional[Iterable[object]] = None,
    since_utc=None,
    until_utc=None,
    game_date_from: Optional[str] = None,
    game_date_to: Optional[str] = None,
    limit: Optional[int] = None,
) -> pd.DataFrame:
    """Prediction log as a DataFrame with the CSV columns. Empty DataFrame if missing or unreachable.

    Optional filters are applied in SQL for Postgres and equivalently in memory for the CSV path.
    Passing game_ids=[] returns an empty frame without hitting the database.
    """
    selected = _validate_columns(columns) if columns is not None else None
    game_id_list = list(game_ids) if game_ids is not None else None
    if game_id_list is not None and not game_id_list:
        return pd.DataFrame(columns=selected or HEADERS)

    if backend() == "csv":
        if not os.path.exists(CSV_PATH):
            return pd.DataFrame(columns=selected or [])
        df = pd.read_csv(CSV_PATH)
        return filter_prediction_log_df(
            df,
            model=model,
            game_ids=game_id_list,
            since_utc=since_utc,
            until_utc=until_utc,
            game_date_from=game_date_from,
            game_date_to=game_date_to,
            columns=selected,
            limit=limit,
        )
    try:
        _ensure_schema()
        sql, params = build_prediction_log_select(
            selected,
            model=model,
            game_ids=game_id_list,
            since_utc=since_utc,
            until_utc=until_utc,
            game_date_from=game_date_from,
            game_date_to=game_date_to,
            limit=limit,
        )

        def fetch(cur):
            cur.execute(sql, params)
            return cur.fetchall()

        rows = _run(fetch)
    except Exception as exc:
        _record_error("load", exc)
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=selected or HEADERS)
    if not df.empty and "predicted_at_utc" in df.columns:
        df["predicted_at_utc"] = df["predicted_at_utc"].map(_format_timestamp)
    return df
