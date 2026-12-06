"""Access control for the public API: diagnostics token gate and a per-client rate limit.

No new dependencies: a constant-time token compare and an in-process sliding window are
enough for a single free-tier instance. Put Cloudflare rate-limiting rules in front for a
shared limit across instances.
"""

from __future__ import annotations

import hmac
import os
import threading
import time
from collections import deque
from typing import Deque, Dict

from fastapi import HTTPException, Request

ADMIN_TOKEN_HEADER = "X-Admin-Token"


def admin_token() -> str:
    return os.environ.get("ADMIN_API_TOKEN", "").strip()


def diagnostics_public() -> bool:
    """Diagnostics stay open on local/full profiles unless a token is configured.

    SERVE_PROFILE=web (the Render image) hides them unless the caller sends the token.
    DIAGNOSTICS_PUBLIC=1 forces them open (not recommended in production).
    """
    if os.environ.get("DIAGNOSTICS_PUBLIC", "").strip().lower() in {"1", "true", "yes"}:
        return True
    if admin_token():
        return False
    return os.environ.get("SERVE_PROFILE", "full").strip().lower() != "web"


def has_admin_token(request: Request) -> bool:
    expected = admin_token()
    supplied = request.headers.get(ADMIN_TOKEN_HEADER, "")
    return bool(expected) and hmac.compare_digest(supplied.encode(), expected.encode())


def can_see_diagnostics(request: Request) -> bool:
    return diagnostics_public() or has_admin_token(request)


def require_diagnostics(request: Request) -> None:
    """FastAPI dependency: 404 (not 401/403) so the route is not advertised."""
    if not can_see_diagnostics(request):
        raise HTTPException(status_code=404, detail="Not Found")


def client_key(request: Request) -> str:
    # Render sits behind Cloudflare; prefer the edge-provided client IP.
    for header in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip"):
        value = request.headers.get(header)
        if value:
            return value.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0):
        self.limit = int(limit)
        self.window = float(window_seconds)
        self._lock = threading.Lock()
        self._hits: Dict[str, Deque[float]] = {}

    def check(self, key: str) -> float:
        """Record a hit; return 0 when allowed, else seconds until the next slot frees up."""
        if self.limit <= 0:
            return 0.0
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(0.1, self.window - (now - hits[0]))
            hits.append(now)
            if len(self._hits) > 10_000:  # drop idle clients so memory stays bounded
                for stale in [k for k, v in self._hits.items() if not v or now - v[-1] >= self.window]:
                    self._hits.pop(stale, None)
            return 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


PREDICT_LIMITER = SlidingWindowLimiter(int(os.environ.get("PREDICT_RATE_LIMIT_PER_MINUTE", "30")))


def enforce_predict_rate_limit(request: Request) -> None:
    """FastAPI dependency for the predict routes. Admin-token callers are exempt."""
    if has_admin_token(request):
        return
    retry_after = PREDICT_LIMITER.check(client_key(request))
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="Too many prediction requests. Try again shortly.",
            headers={"Retry-After": str(int(retry_after) + 1)},
        )
