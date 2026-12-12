"""Retry policy with exponential backoff, equal jitter, and fatal error fast-fail."""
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
    if max_attempts < 1:
        raise ValueError("max_attempts >= 1 required")
    rand = rng or random
    for attempt in range(1, max_attempts + 1):
        try:
            return await fn()
        except FatalAPIError:
            raise
        except TransientAPIError as exc:
            if attempt >= max_attempts:
                raise
            exp = min(max_delay, base_delay * (2 ** (attempt - 1)))
            delay = exp * (0.5 + 0.5 * rand.random())
            if exc.retry_after is not None:
                delay = min(max_delay, max(delay, float(exc.retry_after)))
            await sleep_fn(delay)
        except Exception:
            if attempt >= max_attempts:
                raise
            exp = min(max_delay, base_delay * (2 ** (attempt - 1)))
            await sleep_fn(exp * (0.5 + 0.5 * rand.random()))
