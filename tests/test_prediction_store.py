"""Neon prediction-log helpers: URL resolution, query building, and CSV filter equivalence.

These tests do not need a live database.
"""
from datetime import datetime, timezone

import pandas as pd
import pytest

from api.services import prediction_store as store


CALIBRATION_COLS = ["game_id", "home_team_id", "home_win_probability", "model"]


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch, tmp_path):
    for name in (
        "DATABASE_URL",
        "DEV_DATABASE_URL",
        "DATABASE_URL_UNPOOLED",
        "ALLOW_PRODUCTION_DATABASE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(store, "_REPO_ROOT", str(tmp_path))
    yield


def _write_env(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_normalize_postgres_scheme():
    monkeypatch_url = "postgres://user:pass@ep-example-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require"
    # database_url normalizes through process env
    import os

    os.environ["DATABASE_URL"] = monkeypatch_url
    try:
        assert store.database_url().startswith("postgresql://")
        assert "neon.tech" in store.database_url()
    finally:
        os.environ.pop("DATABASE_URL", None)


def test_is_pooled_and_neon_url():
    pooled = "postgresql://u:p@ep-foo-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require"
    direct = "postgresql://u:p@ep-foo.us-east-2.aws.neon.tech/neondb?sslmode=require"
    assert store.is_pooled_url(pooled) is True
    assert store.is_pooled_url(direct) is False
    assert store.is_neon_url(pooled) is True
    assert store.is_neon_url("postgresql://localhost/db") is False


def test_process_env_database_url_wins(tmp_path, monkeypatch):
    _write_env(tmp_path, ".env.local", "DEV_DATABASE_URL=postgresql://dev-pooler.neon.tech/db\n")
    monkeypatch.setenv("DATABASE_URL", "postgresql://prod-pooler.neon.tech/db")
    assert store.database_url() == "postgresql://prod-pooler.neon.tech/db"


def test_dev_database_url_from_env_local(tmp_path):
    _write_env(
        tmp_path,
        ".env.local",
        "DEV_DATABASE_URL=postgresql://dev-pooler.neon.tech/db\n"
        "DATABASE_URL=postgresql://prod.neon.tech/db\n",
    )
    assert store.database_url() == "postgresql://dev-pooler.neon.tech/db"


def test_file_database_url_ignored_without_opt_in(tmp_path):
    _write_env(tmp_path, ".env.local", "DATABASE_URL=postgresql://prod.neon.tech/db\n")
    assert store.database_url() is None
    assert store.backend() == "csv"


def test_file_database_url_allowed_with_opt_in(tmp_path, monkeypatch):
    _write_env(tmp_path, ".env.local", "DATABASE_URL=postgresql://prod.neon.tech/db\n")
    monkeypatch.setenv("ALLOW_PRODUCTION_DATABASE", "1")
    assert store.database_url() == "postgresql://prod.neon.tech/db"


def test_file_opt_in_flag(tmp_path):
    _write_env(
        tmp_path,
        ".env.local",
        "DATABASE_URL=postgresql://prod.neon.tech/db\nALLOW_PRODUCTION_DATABASE=true\n",
    )
    assert store.database_url() == "postgresql://prod.neon.tech/db"


def test_env_local_overrides_env_file(tmp_path):
    _write_env(tmp_path, ".env", "DEV_DATABASE_URL=postgresql://from-env.neon.tech/db\n")
    _write_env(tmp_path, ".env.local", "DEV_DATABASE_URL=postgresql://from-local.neon.tech/db\n")
    assert store.database_url() == "postgresql://from-local.neon.tech/db"


def test_unpooled_url_prefers_process_env(tmp_path, monkeypatch):
    _write_env(tmp_path, ".env.local", "DATABASE_URL_UNPOOLED=postgresql://file-direct.neon.tech/db\n")
    monkeypatch.setenv("DATABASE_URL", "postgresql://prod-pooler.neon.tech/db")
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", "postgresql://prod-direct.neon.tech/db")
    assert store.database_url() == "postgresql://prod-pooler.neon.tech/db"
    assert store.database_url_unpooled() == "postgresql://prod-direct.neon.tech/db"


def test_unpooled_falls_back_to_app_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://prod-pooler.neon.tech/db")
    assert store.database_url_unpooled() == "postgresql://prod-pooler.neon.tech/db"


def test_unpooled_file_ignored_when_csv_fallback(tmp_path):
    _write_env(tmp_path, ".env.local", "DATABASE_URL_UNPOOLED=postgresql://direct.neon.tech/db\n")
    assert store.database_url() is None
    assert store.database_url_unpooled() is None


def test_build_select_full_table_no_filters():
    sql, params = store.build_prediction_log_select()
    assert sql == (
        "SELECT predicted_at_utc, game_id, game_date, model, home_team_id, away_team_id, "
        "home_win_probability, away_win_probability, availability_rows, availability_age_hours, "
        "availability_is_stale, availability_is_empty FROM prediction_log ORDER BY id"
    )
    assert params == []
    assert "PREPARE" not in sql.upper()
    assert "SET " not in sql.upper()


def test_build_select_calibration_filters():
    sql, params = store.build_prediction_log_select(
        CALIBRATION_COLS,
        model="Champion",
        game_ids=["0022400001", "0022400002"],
        limit=500,
    )
    assert sql == (
        "SELECT game_id, home_team_id, home_win_probability, model FROM prediction_log "
        "WHERE LOWER(model) = LOWER(%s) AND game_id = ANY(%s) ORDER BY id LIMIT %s"
    )
    assert params == ["Champion", ["0022400001", "0022400002"], 500]
    # Placeholders only; values are not interpolated into the SQL string.
    assert "0022400001" not in sql
    assert "Champion" not in sql


def test_build_select_date_window():
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    sql, params = store.build_prediction_log_select(
        since_utc=start,
        game_date_from="2026-11-01",
        game_date_to="2026-12-01",
    )
    assert "predicted_at_utc >= %s" in sql
    assert "game_date >= %s" in sql
    assert "game_date <= %s" in sql
    assert params[0] is start
    assert params[1:] == ["2026-11-01", "2026-12-01"]


def test_build_select_rejects_unknown_columns():
    with pytest.raises(ValueError, match="unknown"):
        store.build_prediction_log_select(["not_a_column"])


def test_schema_defines_filter_indexes():
    joined = "\n".join(store.INDEX_STATEMENTS)
    assert "CREATE INDEX IF NOT EXISTS prediction_log_game_id_idx" in joined
    assert "CREATE INDEX IF NOT EXISTS prediction_log_model_game_id_idx" in joined
    assert "LOWER(model), game_id" in joined
    assert "prediction_log_predicted_at_utc_idx" in joined
    assert "prediction_log_game_date_idx" in joined


def test_pool_max_default_is_small():
    assert store._POOL_MAX <= 4
    assert store._POOL_MIN == 1


def _sample_log_df():
    return pd.DataFrame(
        [
            {
                "predicted_at_utc": "2026-11-01T12:00:00+00:00",
                "game_id": "100",
                "game_date": "2026-11-01",
                "model": "champion",
                "home_team_id": 1,
                "away_team_id": 2,
                "home_win_probability": 0.6,
                "away_win_probability": 0.4,
                "availability_rows": 1,
                "availability_age_hours": 0.0,
                "availability_is_stale": False,
                "availability_is_empty": False,
            },
            {
                "predicted_at_utc": "2026-11-20T12:00:00+00:00",
                "game_id": "200",
                "game_date": "2026-11-20",
                "model": "tree",
                "home_team_id": 3,
                "away_team_id": 4,
                "home_win_probability": 0.55,
                "away_win_probability": 0.45,
                "availability_rows": 1,
                "availability_age_hours": 0.0,
                "availability_is_stale": False,
                "availability_is_empty": False,
            },
            {
                "predicted_at_utc": "2026-12-01T12:00:00+00:00",
                "game_id": "300",
                "game_date": "2026-12-01",
                "model": "CHAMPION",
                "home_team_id": 5,
                "away_team_id": 6,
                "home_win_probability": 0.7,
                "away_win_probability": 0.3,
                "availability_rows": 1,
                "availability_age_hours": 0.0,
                "availability_is_stale": False,
                "availability_is_empty": False,
            },
        ]
    )


def test_csv_filter_matches_select_semantics(tmp_path, monkeypatch):
    csv_path = tmp_path / "prediction_log.csv"
    _sample_log_df().to_csv(csv_path, index=False)
    monkeypatch.setattr(store, "CSV_PATH", str(csv_path))
    assert store.backend() == "csv"

    full = store.load_prediction_log_df()
    assert list(full["game_id"].astype(str)) == ["100", "200", "300"]

    filtered = store.load_prediction_log_df(
        CALIBRATION_COLS,
        model="champion",
        game_ids=["100", "300", "999"],
    )
    assert list(filtered.columns) == CALIBRATION_COLS
    assert list(filtered["game_id"].astype(str)) == ["100", "300"]
    assert set(filtered["model"].str.lower()) == {"champion"}

    windowed = store.load_prediction_log_df(
        game_date_from="2026-11-15",
        game_date_to="2026-12-01",
    )
    assert list(windowed["game_id"].astype(str)) == ["200", "300"]

    limited = store.load_prediction_log_df(limit=1)
    assert len(limited) == 1
    assert str(limited.iloc[0]["game_id"]) == "100"


def test_empty_game_ids_short_circuit_without_csv(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "CSV_PATH", str(tmp_path / "missing.csv"))
    df = store.load_prediction_log_df(CALIBRATION_COLS, game_ids=[])
    assert df.empty
    assert list(df.columns) == CALIBRATION_COLS


def test_calibration_loader_passes_model_and_game_ids(api, monkeypatch):
    captured = {}

    def fake_load(columns=None, **kwargs):
        captured["columns"] = list(columns)
        captured["kwargs"] = kwargs
        return pd.DataFrame(
            {
                "game_id": ["1"],
                "home_team_id": [1610612738],
                "home_win_probability": [0.6],
                "model": ["champion"],
            }
        )

    monkeypatch.setattr(api.prediction_store, "load_prediction_log_df", fake_load)
    monkeypatch.setattr(api.prediction_store, "backend", lambda: "postgres")
    out = api._load_prediction_log_for_calibration("champion", ["1", "2"])
    assert captured["columns"] == list(api.CALIBRATION_LOG_COLUMNS)
    assert captured["kwargs"]["model"] == "champion"
    assert captured["kwargs"]["game_ids"] == ["1", "2"]
    assert len(out) == 1


def test_historical_halfwidth_loads_only_completed_games(api, monkeypatch, tmp_path):
    actual = pd.DataFrame(
        {
            "GAME_ID": ["100", "300"],
            "TEAM_ID": [1, 5],
            "WIN": [1, 0],
        }
    )
    processed = tmp_path / "games_with_features.csv"
    actual.to_csv(processed, index=False)
    monkeypatch.setattr(api, "PROCESSED_DATA_PATH", str(processed))

    captured = {}

    def fake_load(columns=None, **kwargs):
        captured["kwargs"] = kwargs
        return pd.DataFrame(
            {
                "game_id": ["100", "300"],
                "home_team_id": [1, 5],
                "home_win_probability": [0.8, 0.2],
                "model": ["champion", "champion"],
            }
        )

    monkeypatch.setattr(api.prediction_store, "load_prediction_log_df", fake_load)
    monkeypatch.setattr(api, "read_csv_cached", lambda path: pd.read_csv(path))

    halfwidth, rows = api._historical_calibrated_halfwidth("champion", default_halfwidth=0.08)
    assert captured["kwargs"]["model"] == "champion"
    assert captured["kwargs"]["game_ids"] == ["100", "300"]
    assert rows == 2
    assert 0.03 <= halfwidth <= 0.35
