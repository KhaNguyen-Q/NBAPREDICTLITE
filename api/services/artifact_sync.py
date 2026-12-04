"""Pull data/model releases from Cloudflare R2 and keep them fresh while the API runs."""
from __future__ import annotations

import asyncio
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

_DEFAULT_SYNC_MINUTES = 15.0


def _sync_interval_seconds() -> float:
    seconds = os.environ.get("ARTIFACT_SYNC_SECONDS", "").strip()
    if seconds:
        return max(1.0, float(seconds))
    minutes = os.environ.get("ARTIFACT_SYNC_MINUTES", "").strip()
    return max(1.0, float(minutes or _DEFAULT_SYNC_MINUTES) * 60.0)


def is_enabled() -> bool:
    try:
        from scripts.r2_sync import is_configured
    except ImportError:
        return False
    return is_configured()


class ArtifactSync:
    def __init__(
        self,
        dest_root: Path,
        on_models_changed: Optional[Callable[[], None]] = None,
        on_data_changed: Optional[Callable[[], None]] = None,
    ):
        self.dest_root = Path(dest_root)
        self.on_models_changed = on_models_changed
        self.on_data_changed = on_data_changed
        self.data_version: Optional[str] = None
        self.model_version: Optional[str] = None
        self.last_sync_utc: Optional[str] = None
        self.last_error: Optional[str] = None
        self._lock = threading.Lock()
        self._task: Optional[asyncio.Task] = None

    def status(self) -> dict:
        return {
            "artifact_sync_enabled": is_enabled(),
            "data_version": self.data_version,
            "model_version": self.model_version,
            "last_sync_utc": self.last_sync_utc,
            "last_sync_error": self.last_error,
        }

    def sync_once(self) -> dict:
        """Pull data, then models. Never raises; on error the API keeps serving what it has."""
        with self._lock:
            try:
                from scripts.r2_sync import fetch_latest, get_client

                client = get_client()
                data = fetch_latest(
                    "data", dest_root=self.dest_root, current_version=self.data_version, client=client
                )
                if data["changed"]:
                    self.data_version = data["version"]
                    if self.on_data_changed is not None:
                        self.on_data_changed()

                models = fetch_latest(
                    "models", dest_root=self.dest_root, current_version=self.model_version, client=client
                )
                if models["changed"]:
                    if self.on_models_changed is not None:
                        self.on_models_changed()
                    self.model_version = models["version"]

                self.last_sync_utc = datetime.now(timezone.utc).isoformat()
                self.last_error = None
                if data["changed"] or models["changed"]:
                    print(
                        f"Artifact sync: data={self.data_version} models={self.model_version}",
                        flush=True,
                    )
                return {"data": data, "models": models}
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                print(f"Warning: artifact sync failed, keeping current artifacts: {self.last_error}", flush=True)
                return {"error": self.last_error}

    async def _loop(self, interval_seconds: float) -> None:
        while True:
            await asyncio.sleep(interval_seconds)
            await asyncio.to_thread(self.sync_once)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(_sync_interval_seconds()), name="artifact-sync")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
