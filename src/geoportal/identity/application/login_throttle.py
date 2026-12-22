"""Brake on password guessing: N failures for an email from an IP close it for some minutes."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable


class LoginThrottle:
    def __init__(self, max_failures: int, lockout_seconds: float, max_keys: int = 10_000,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._max = max_failures
        self._window = lockout_seconds
        self._max_keys = max_keys
        self._clock = clock
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    @property
    def minutes(self) -> int:
        return max(1, round(self._window / 60))

    def _recent(self, key: str, now: float) -> list[float]:
        times = [t for t in self._failures.get(key, []) if now - t < self._window]
        if times:
            self._failures[key] = times
        else:
            self._failures.pop(key, None)
        return times

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key, self._clock())) >= self._max

    def failed(self, key: str) -> None:
        with self._lock:
            if len(self._failures) > self._max_keys:
                self._failures.clear()
            now = self._clock()
            self._failures[key] = [*self._recent(key, now), now]

    def succeeded(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
