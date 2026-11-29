"""Resolve NBA player headshot URLs (NBA CDN by PERSON_ID — not Google)."""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

import pandas as pd

PLAYERS_RAW_PATH = os.path.join("data", "raw", "players_raw.csv")
NBA_HEADSHOT_TEMPLATE = os.environ.get(
    "NBA_HEADSHOT_URL_TEMPLATE",
    "https://cdn.nba.com/headshots/nba/latest/260x190/{person_id}.png",
)


def nba_headshot_url(person_id: int) -> str:
    return NBA_HEADSHOT_TEMPLATE.format(person_id=int(person_id))


def _player_name_lookup() -> Dict[int, str]:
    if not os.path.exists(PLAYERS_RAW_PATH):
        return {}
    try:
        df = pd.read_csv(PLAYERS_RAW_PATH)
    except Exception:
        return {}
    if df.empty or "PLAYER_ID" not in df.columns:
        return {}
    name_col = "PLAYER_NAME" if "PLAYER_NAME" in df.columns else None
    if name_col is None and "PLAYER_NAME.1" in df.columns:
        name_col = "PLAYER_NAME.1"
    out: Dict[int, str] = {}
    for _, row in df.iterrows():
        try:
            pid = int(row["PLAYER_ID"])
        except Exception:
            continue
        name = str(row.get(name_col) or "").strip() if name_col else ""
        out[pid] = name or f"Player {pid}"
    return out


def resolve_player_photo(player_id: int) -> Dict[str, Any]:
    """Backend-resolved photo payload for a NBA PERSON_ID / PLAYER_ID."""
    try:
        pid = int(player_id)
    except Exception as exc:
        raise ValueError("player_id must be an integer PERSON_ID") from exc
    if pid <= 0:
        raise ValueError("player_id must be positive")

    names = _player_name_lookup()
    return {
        "player_id": pid,
        "player_name": names.get(pid),
        "photo_url": nba_headshot_url(pid),
        "provider": "nba_cdn",
        "source": "cdn.nba.com/headshots",
    }


def attach_photo_url(player: Dict[str, Any]) -> Dict[str, Any]:
    """Embed photo_url on a player projection dict when player_id is present."""
    if not isinstance(player, dict):
        return player
    pid = player.get("player_id")
    if pid is None:
        return player
    try:
        player = dict(player)
        player["photo_url"] = nba_headshot_url(int(pid))
    except Exception:
        pass
    return player
