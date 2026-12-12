"""Retry policy and error hierarchy (starter with missing backoff & misclassified errors)."""
import asyncio
import random


class FatalAPIError(Exception):
    """Non-retryable client/validation error (4xx other than 429)."""


class TransientAPIError(Exception):
    """Retryable upstream/network error (429 / 5xx / timeout)."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


async def retry_async(
    fn,
    *,
    max_attempts: int = 4,
    base_delay: float = 0.05,
    max_delay: float = 1.0,
    rng: random.Random | None = None,
    sleep_fn=asyncio.sleep,
):
    """Execute async callable `fn()` with bounded exponential backoff + jitter."""
    # BUG: Retries FatalAPIError too, uses linear fixed sleep ignoring base_delay/max_delay/retry_after/rng!
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await fn()
        except Exception as exc:
            last_exc = exc
            if attempt >= max_attempts:
                raise
            await sleep_fn(base_delay)
    raise last_exc
