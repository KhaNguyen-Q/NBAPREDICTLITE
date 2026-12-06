"""Parse each CSV artifact once per file version instead of once per call.

The player-projection path used to re-read ``games_with_features.csv`` (and the
injury / player-log CSVs) for every rostered player, so one POST /predict/team
parsed ~120 CSV files. On a shared-CPU host that pushed the request past every
proxy timeout. Files are keyed by (mtime, size), so an R2 artifact sync that
replaces a file is picked up on the next read without an explicit flush.
"""

from __future__ import annotations

import os
import threading
from typing import Dict, Tuple

import pandas as pd

_lock = threading.Lock()
_frames: Dict[Tuple[str, Tuple], Tuple[Tuple[int, int], pd.DataFrame]] = {}
_stats = {"parses": 0, "hits": 0}


def _signature(path: str) -> Tuple[int, int]:
    st = os.stat(path)
    return (st.st_mtime_ns, st.st_size)


def read_csv_cached(path: str, **kwargs) -> pd.DataFrame:
    """Return a private copy of the parsed CSV; callers may mutate it freely.

    Raises the same exceptions as ``pd.read_csv`` / ``os.stat`` so existing
    ``try/except`` fallbacks keep working.
    """
    sig = _signature(path)
    key = (os.path.abspath(path), tuple(sorted(kwargs.items())))
    with _lock:
        cached = _frames.get(key)
        if cached is not None and cached[0] == sig:
            _stats["hits"] += 1
            return cached[1].copy()
    frame = pd.read_csv(path, **kwargs)
    with _lock:
        _frames[key] = (sig, frame)
        _stats["parses"] += 1
    return frame.copy()


def data_signature(*paths: str) -> Tuple:
    """Cheap version stamp for a set of artifacts (missing files count as None)."""
    out = []
    for path in paths:
        try:
            out.append(_signature(path))
        except OSError:
            out.append(None)
    return tuple(out)


def clear() -> None:
    with _lock:
        _frames.clear()


def stats() -> Dict[str, int]:
    with _lock:
        return dict(_stats, entries=len(_frames))
