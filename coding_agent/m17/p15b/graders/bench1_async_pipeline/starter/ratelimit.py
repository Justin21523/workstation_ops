"""Token-bucket rate limiter (starter with concurrency race & burst bugs)."""
import asyncio
import time


class TokenBucket:
    def __init__(self, rate_per_sec: float, capacity: float, clock=time.monotonic):
        if rate_per_sec <= 0 or capacity < 1:
            raise ValueError("rate_per_sec > 0 and capacity >= 1 required")
        self.rate = float(rate_per_sec)
        self.capacity = float(capacity)
        self._clock = clock
        self._tokens = float(capacity)
        self._last = self._clock()
        self.acquired_count = 0

    async def acquire(self, tokens: float = 1.0) -> None:
        if tokens <= 0 or tokens > self.capacity:
            raise ValueError("invalid token request")
        # BUG 1: No asyncio.Lock() — multiple coroutines read stale _tokens simultaneously!
        now = self._clock()
        elapsed = max(0.0, now - self._last)
        self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
        self._last = now
        if self._tokens < tokens:
            wait = (tokens - self._tokens) / self.rate
            await asyncio.sleep(wait)
            # BUG 2: Does not re-check or re-refill under lock after sleep; overshoots into negative tokens
        self._tokens -= tokens
        self.acquired_count += 1
