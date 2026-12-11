"""Shared per-model requests-per-minute limiter with a global rate-limit pause."""

from __future__ import annotations

from collections import deque
import threading
import time
from typing import Callable, Mapping

from ObyG.core.config import DEFAULT_RATE_PAUSE_SEC, RATE_WINDOW_SEC, clean_rpm_overrides

# ~80% of the known AI Studio free-tier RPM; models not matched here are unlimited (reactive 429 only).
_DEFAULT_RPM_RULES: tuple[tuple[str, int], ...] = (
    ("flash-lite", 12),
    ("hydrogen", 4),
    ("flash", 4),
)


def default_rpm_for_model(model: str) -> int | None:
    """Return the default RPM for a model name, or None when unknown (no proactive limit)."""
    lower = (model or "").lower()
    for marker, rpm in _DEFAULT_RPM_RULES:
        if marker in lower:
            return rpm
    return None




class RateLimiter:
    """Sliding-window RPM limiter shared by all workers; one window per model."""

    def __init__(
        self,
        overrides: Mapping[str, int] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._overrides = clean_rpm_overrides(overrides or {})
        self._clock = clock
        self._lock = threading.Lock()
        self._windows: dict[str, deque[float]] = {}
        self._pause_until = 0.0
        self._pause_announced = False

    def set_overrides(self, overrides: Mapping[str, int] | None) -> None:
        with self._lock:
            self._overrides = clean_rpm_overrides(overrides or {})

    def rpm_for(self, model: str) -> int | None:
        with self._lock:
            return self._overrides.get(model, default_rpm_for_model(model))

    def pause_all(self, seconds: float | None = None) -> bool:
        """Pause every worker for `seconds`. Returns True only for the first caller of a pause episode."""
        duration = DEFAULT_RATE_PAUSE_SEC if seconds is None else max(0.0, float(seconds))
        now = self._clock()
        with self._lock:
            new_episode = now >= self._pause_until
            self._pause_until = max(self._pause_until, now + duration)
            return new_episode

    def _next_wait(self, model: str) -> float:
        """Return seconds to wait, or 0.0 after recording a slot (caller holds no lock)."""
        with self._lock:
            now = self._clock()
            if now < self._pause_until:
                return self._pause_until - now
            rpm = self._overrides.get(model, default_rpm_for_model(model))
            if rpm is None:
                return 0.0
            window = self._windows.setdefault(model, deque())
            while window and now - window[0] >= RATE_WINDOW_SEC:
                window.popleft()
            if len(window) < rpm:
                window.append(now)
                return 0.0
            return RATE_WINDOW_SEC - (now - window[0])

    def acquire(self, model: str, wait_fn: Callable[[float], bool] | None = None) -> bool:
        """Block until a request slot is free. `wait_fn(sec)` returns False to abort (Stop/fatal)."""
        sleep = wait_fn or (lambda sec: (time.sleep(sec), True)[1])
        while True:
            wait = self._next_wait(model)
            if wait <= 0.0:
                return True
            if not sleep(wait):
                return False
