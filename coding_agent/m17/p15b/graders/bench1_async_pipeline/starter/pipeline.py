"""Async batch client & pipeline runner (starter with race, ordering loss, & no semaphore)."""
import asyncio
from ratelimit import TokenBucket
from retry import TransientAPIError, FatalAPIError, retry_async


async def fetch_record(item_id: int, transport, limiter: TokenBucket, stats: dict, **retry_kw):
    async def _call():
        await limiter.acquire(1.0)
        stats["attempts"] = stats.get("attempts", 0) + 1
        return await transport(item_id)

    return await retry_async(_call, **retry_kw)


async def run_pipeline(
    item_ids: list[int],
    transport,
    *,
    rate_per_sec: float = 20.0,
    capacity: float = 4.0,
    max_concurrency: int = 4,
    max_attempts: int = 4,
    base_delay: float = 0.02,
    max_delay: float = 0.25,
    rng=None,
    sleep_fn=asyncio.sleep,
) -> dict:
    """Process all item_ids returning ordered results, failures dict, and accurate stats."""
    limiter = TokenBucket(rate_per_sec=rate_per_sec, capacity=capacity)
    stats = {"attempts": 0, "succeeded": 0, "failed": 0}
    results = []
    errors = {}

    # BUG 1: No asyncio.Semaphore(max_concurrency) bounding inflight tasks
    # BUG 2: Appends out of completion order instead of preserving input order
    # BUG 3: Fails to isolate per-item exceptions — single FatalAPIError crashes gather!
    async def _worker(item_id: int):
        res = await fetch_record(
            item_id,
            transport,
            limiter,
            stats,
            max_attempts=max_attempts,
            base_delay=base_delay,
            max_delay=max_delay,
            rng=rng,
            sleep_fn=sleep_fn,
        )
        results.append(res)
        stats["succeeded"] += 1

    await asyncio.gather(*(_worker(i) for i in item_ids))
    return {"results": results, "errors": errors, "stats": stats, "limiter_acquired": limiter.acquired_count}
