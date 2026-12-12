"""Bounded-concurrency, order-preserving async batch pipeline."""
import asyncio
from ratelimit import TokenBucket
from retry import retry_async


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
    """Process all item_ids returning ordered results, isolated errors dict, and accurate stats."""
    if max_concurrency < 1:
        raise ValueError("max_concurrency >= 1 required")
    limiter = TokenBucket(rate_per_sec=rate_per_sec, capacity=capacity)
    sem = asyncio.Semaphore(max_concurrency)
    stats = {"attempts": 0, "succeeded": 0, "failed": 0}
    ordered = [None] * len(item_ids)
    ok_mask = [False] * len(item_ids)
    errors = {}

    async def _worker(idx: int, item_id: int):
        async with sem:
            try:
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
                ordered[idx] = res
                ok_mask[idx] = True
                stats["succeeded"] += 1
            except Exception as exc:
                errors[item_id] = f"{type(exc).__name__}: {exc}"
                stats["failed"] += 1

    await asyncio.gather(*(_worker(idx, iid) for idx, iid in enumerate(item_ids)))
    results = [ordered[idx] for idx, ok in enumerate(ok_mask) if ok]
    return {"results": results, "errors": errors, "stats": stats, "limiter_acquired": limiter.acquired_count}
