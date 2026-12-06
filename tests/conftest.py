import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# api.main reads artifacts relative to the working directory and checks env at import time.
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
os.environ.setdefault("STRICT_STARTUP_CHECKS", "0")
os.environ.setdefault("REFRESH_SCHEDULE_ON_STARTUP", "0")
os.environ.setdefault("LOAD_PLAYER_MODEL", "0")
for _name in (
    "DATABASE_URL",
    "DEV_DATABASE_URL",
    "DATABASE_URL_UNPOOLED",
    "ALLOW_PRODUCTION_DATABASE",
):
    os.environ.pop(_name, None)


@pytest.fixture()
def api(monkeypatch):
    import pandas as pd
    import api.main as main
    from api.services import frame_cache

    from api.services import access

    frame_cache.clear()
    main.CACHE._store.clear()
    access.PREDICT_LIMITER.reset()

    # The checked-in schedule is a dated snapshot; drop the "today or later" cut so tests
    # keep working after those dates pass.
    def _upcoming_without_date_cut():
        df = pd.read_csv(main.UPCOMING_GAMES_PATH)
        df["GAME_DATE"] = pd.to_datetime(df["GAME_DATE"], errors="coerce")
        df["HOME_TEAM_ID"] = df["HOME_TEAM_ID"].astype(int)
        df["AWAY_TEAM_ID"] = df["AWAY_TEAM_ID"].astype(int)
        df["GAME_DATE_ONLY"] = df["GAME_DATE"].dt.date
        return df

    monkeypatch.setattr(main, "_load_upcoming_games_df", _upcoming_without_date_cut)
    logged = []
    monkeypatch.setattr(main.prediction_store, "append_prediction", lambda row: logged.append(row))
    monkeypatch.setattr(main, "_fetch_game_headlines", lambda *a, **k: [])
    main._test_logged = logged
    return main
