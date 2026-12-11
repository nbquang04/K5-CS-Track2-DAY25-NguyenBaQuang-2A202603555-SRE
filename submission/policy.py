from __future__ import annotations

import random
import threading
import time


CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 3,
    "request_timeout_s": 1.2,
    "max_inflight": 12,
    "tenant_rate_per_s": 9.0,
    "tenant_burst": 14,
    "breaker_failure_threshold": 5,
    "breaker_reset_s": 1.0,
}


def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    jitter = rng.uniform(0.0, 0.025 * 2 ** min(max(attempt - 1, 0), 3))
    return max(retry_after_s or 0.0, jitter)


def is_retryable(status: int) -> bool:
    # Waiting for the shared per-key provider quota risks spending the TTFT budget.
    return status in {502, 503, 504}


class CircuitBreaker:
    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self.failures = 0
        self.opened_at = 0.0
        self.probe_thread = None
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            if self.state == "closed":
                return True
            if self.state == "open" and time.monotonic() - self.opened_at >= self.reset_s:
                self.state = "half-open"
                self.probe_thread = threading.current_thread()
                return True
            return False

    def record(self, success: bool) -> None:
        with self.lock:
            if self.state == "open":
                return
            if self.state == "half-open":
                if self.probe_thread is not threading.current_thread():
                    return
                self.probe_thread = None
                self.failures = 0
                if success:
                    self.state = "closed"
                else:
                    self.state = "open"
                    self.opened_at = time.monotonic()
                return
            if success:
                self.failures = 0
            else:
                self.failures += 1
                if self.failures >= self.failure_threshold:
                    self.state = "open"
                    self.opened_at = time.monotonic()


class TokenBucket:
    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = rate_per_s
        self.burst = burst
        self.tokens = float(burst)
        self.updated_at = time.monotonic()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            current = time.monotonic()
            self.tokens = min(self.burst, self.tokens + (current - self.updated_at) * self.rate_per_s)
            self.updated_at = current
            if self.tokens < 1:
                return False
            self.tokens -= 1
            return True


def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    return inflight >= CONFIG["max_inflight"]


def now() -> float:
    return time.monotonic()
