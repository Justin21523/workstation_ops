"""Thread/coroutine-safe token-bucket rate limiter."""
import asyncio
import time


class TokenBucket:
    def __init__(self, rate_per_sec: float, capacity: float, clock=time.monotonic, sleep_fn=asyncio.sleep):
        if rate_per_sec <= 0 or capacity < 1:
            raise ValueError("rate_per_sec > 0 and capacity >= 1 required")
        self.rate = float(rate_per_sec)
        self.capacity = float(capacity)
        self._clock = clock
        self._sleep = sleep_fn
        self._tokens = float(capacity)
        self._last = self._clock()
        self._lock = asyncio.Lock()
        self.acquired_count = 0

    def _refill(self) -> None:
        now = self._clock()
        elapsed = max(0.0, now - self._last)
        if elapsed > 0.0:
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
            self._last = now

    async def acquire(self, tokens: float = 1.0) -> None:
        if tokens <= 0 or tokens > self.capacity:
            raise ValueError("invalid token request")
        async with self._lock:
            while True:
                self._refill()
                if self._tokens + 1e-12 >= tokens:
                    self._tokens = max(0.0, self._tokens - tokens)
                    self.acquired_count += 1
                    return
                wait = max((tokens - self._tokens) / self.rate, 1e-9)
                await self._sleep(wait)
