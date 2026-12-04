"""Prediction log storage: hosted Postgres when DATABASE_URL is set, else reports/prediction_log.csv.

psycopg2 is imported lazily so local CSV-only development does not need it installed.
"""
from __future__ import annotations

import csv
import os
import threading
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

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

_POOL_MIN = 1
_POOL_MAX = int(os.environ.get("DATABASE_POOL_MAX", "4"))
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


def _database_url_from_env_files() -> str:
    """Local dev: `neon init` writes DATABASE_URL to .env.local. Only this one key is read."""
    try:
        from dotenv import dotenv_values
    except ImportError:
        return ""
    for name in (".env.local", ".env"):
        path = os.path.join(_REPO_ROOT, name)
        if os.path.exists(path):
            value = dotenv_values(path).get("DATABASE_URL")
            if value:
                return value
    return ""


def database_url() -> Optional[str]:
    raw = os.environ.get("DATABASE_URL") or _database_url_from_env_files()
    raw = raw.strip().strip('"').strip("'")
    if not raw:
        return None
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://"):]
    return raw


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
            raise RuntimeError(f"database unreachable, retrying in <{_CONNECT_BACKOFF_SECONDS:.0f}s: {_connect_error}")
        from psycopg2.pool import ThreadedConnectionPool

        try:
            _pool = ThreadedConnectionPool(
                _POOL_MIN,
                _POOL_MAX,
                dsn=dsn,
                connect_timeout=_CONNECT_TIMEOUT_SECONDS,
                application_name="nba-predictor",
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=3,
            )
        except Exception as exc:
            # Without a backoff every request would wait out connect_timeout while the DB is down.
            _connect_retry_at = time.monotonic() + _CONNECT_BACKOFF_SECONDS
            _connect_error = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
            raise
        _pool_dsn = dsn
        return _pool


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
                with conn:
                    with conn.cursor() as cur:
                        return fn(cur)
            except (psycopg2.OperationalError, psycopg2.InterfaceError):
                broken = True
                if attempt == attempts - 1:
                    raise
            finally:
                try:
                    pool.putconn(conn, close=broken or bool(conn.closed))
                except Exception:
                    pass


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
        cur.execute(f"CREATE INDEX IF NOT EXISTS {TABLE_NAME}_game_id_idx ON {TABLE_NAME} (game_id)")

    _run(create)
    _schema_ready = True
    _last_error = None


def init_store() -> str:
    """Create the Postgres table when DATABASE_URL is set. Never raises; returns the active backend."""
    active = backend()
    if active == "postgres":
        try:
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


def load_prediction_log_df() -> pd.DataFrame:
    """Prediction log as a DataFrame with the CSV columns. Empty DataFrame if missing or unreachable."""
    if backend() == "csv":
        if not os.path.exists(CSV_PATH):
            return pd.DataFrame()
        return pd.read_csv(CSV_PATH)
    try:
        _ensure_schema()

        def fetch(cur):
            cur.execute(f"SELECT {', '.join(HEADERS)} FROM {TABLE_NAME} ORDER BY id")
            return cur.fetchall()

        rows = _run(fetch)
    except Exception as exc:
        _record_error("load", exc)
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=HEADERS)
    if not df.empty:
        df["predicted_at_utc"] = df["predicted_at_utc"].map(_format_timestamp)
    return df
