"""Thread-safe in-process sliding-window rate limiting and login abuse protection."""

from collections import deque
import threading
import time

from fastapi import HTTPException, Request, status

from app.core.config import Settings


class SlidingWindowRateLimiter:
    """Bounded in-process sliding-window rate limiter (single-worker scope; use Redis for multi-worker deployments)."""

    def __init__(self, *, max_buckets: int = 10000) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._max_buckets = max_buckets

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()

    def _prune_or_evict(self, *, cutoff: float) -> None:
        stale_keys = [
            k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff
        ]
        for k in stale_keys:
            self._buckets.pop(k, None)
        while len(self._buckets) >= self._max_buckets:
            oldest_key = next(iter(self._buckets), None)
            if oldest_key is None:
                break
            self._buckets.pop(oldest_key, None)

    def hit(self, *, key: str, max_requests: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            if key not in self._buckets and len(self._buckets) >= self._max_buckets:
                self._prune_or_evict(cutoff=cutoff)
            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests. Please wait before trying again.",
                    headers={"Retry-After": str(window_seconds)},
                )
            bucket.append(now)


rate_limiter = SlidingWindowRateLimiter()


def resolve_client_ip(request: Request, settings: Settings) -> str:
    """Extract client IP honoring X-Forwarded-For only when direct peer matches TRUSTED_PROXY_HOSTS."""
    peer_host = request.client.host if request.client else "unknown"
    trusted = {
        h.strip()
        for h in getattr(settings, "TRUSTED_PROXY_HOSTS", "").split(",")
        if h.strip()
    }
    if peer_host in trusted:
        forwarded_for = (request.headers.get("x-forwarded-for") or "").strip()
        if forwarded_for:
            parts = [p.strip() for p in forwarded_for.split(",") if p.strip()]
            for candidate in reversed(parts):
                if candidate not in trusted:
                    return candidate
            return parts[0]
    return peer_host


def enforce_auth_rate_limit(
    request: Request, *, scope: str, settings: Settings, max_per_minute: int = 30
) -> None:
    if not getattr(settings, "RATE_LIMIT_ENABLED", True):
        return
    # Allow higher limit in automated tests unless explicitly testing throttling
    limit = max_per_minute
    if settings.APP_ENV.strip().lower() == "test":
        limit = getattr(settings, "TEST_AUTH_RATE_LIMIT_PER_MINUTE", max_per_minute)
    client_ip = resolve_client_ip(request, settings)
    rate_limiter.hit(key=f"{scope}:{client_ip}", max_requests=limit, window_seconds=60)
