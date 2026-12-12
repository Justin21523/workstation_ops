#!/usr/bin/env python3
"""Host-immutable grader for Bench 1: Multi-module Async API Pipeline."""
import argparse
import asyncio
import json
import os
import random
import shutil
import sys
import tempfile
import time


def _purge_modules():
    for name in ("ratelimit", "retry", "pipeline"):
        sys.modules.pop(name, None)


def grade_repo(repo_dir: str) -> dict:
    failures = []
    checks = {}
    repo_dir = os.path.abspath(repo_dir)
    for req in ("ratelimit.py", "retry.py", "pipeline.py"):
        if not os.path.isfile(os.path.join(repo_dir, req)):
            failures.append(f"missing required module: {req}")
    if failures:
        return {"passed": False, "failures": failures, "checks": checks}

    _purge_modules()
    sys.path.insert(0, repo_dir)
    try:
        import ratelimit
        import retry
        import pipeline
    except Exception as ex:
        return {"passed": False, "failures": [f"import error: {ex}"], "checks": checks}
    finally:
        if sys.path and sys.path[0] == repo_dir:
            sys.path.pop(0)

    async def _run_all():
        # 1. Rate limiter race & token invariant test (virtual clock + burst check)
        t_now = [0.0]

        def vclock():
            return t_now[0]

        async def vsleep(dt):
            t_now[0] += max(0.0, float(dt))

        if "sleep_fn" in ratelimit.TokenBucket.__init__.__code__.co_varnames:
            tb = ratelimit.TokenBucket(rate_per_sec=10.0, capacity=2.0, clock=vclock, sleep_fn=vsleep)
        else:
            # Fallback if candidate uses asyncio.sleep with real clock: still test real timing below
            tb = ratelimit.TokenBucket(rate_per_sec=50.0, capacity=2.0)

        t0 = time.monotonic()
        try:
            await asyncio.gather(*(tb.acquire(1.0) for _ in range(12)))
            elapsed = t_now[0] if "sleep_fn" in ratelimit.TokenBucket.__init__.__code__.co_varnames else (time.monotonic() - t0)
            # 12 tokens at capacity=2 -> must refill 10 tokens -> >= 0.9s (vclock) or >= 0.18s (50/s fallback)
            min_expected = 0.95 if "sleep_fn" in ratelimit.TokenBucket.__init__.__code__.co_varnames else 0.17
            checks["ratelimit_race"] = {
                "acquired": tb.acquired_count,
                "tokens_remaining": round(tb._tokens, 4),
                "elapsed": round(elapsed, 4),
            }
            if tb.acquired_count != 12:
                failures.append(f"TokenBucket acquired_count={tb.acquired_count}, expected 12")
            if tb._tokens < -1e-6:
                failures.append(f"TokenBucket overshot negative tokens={tb._tokens}")
            if elapsed < min_expected:
                failures.append(f"TokenBucket burst/rate race: 12 acquires finished in {elapsed:.4f}s < {min_expected}s")
        except Exception as ex:
            failures.append(f"ratelimit test crashed: {ex}")

        # 2. Retry policy: FatalAPIError fast-fail & exponential backoff + retry_after
        sleeps = []

        async def record_sleep(d):
            sleeps.append(d)

        fatal_calls = 0

        async def fail_fatal():
            nonlocal fatal_calls
            fatal_calls += 1
            raise retry.FatalAPIError("bad request 400")

        try:
            await retry.retry_async(fail_fatal, max_attempts=4, base_delay=0.05, max_delay=0.5, sleep_fn=record_sleep)
            failures.append("retry_async did not raise FatalAPIError")
        except retry.FatalAPIError:
            pass
        if fatal_calls != 1 or len(sleeps) != 0:
            failures.append(f"FatalAPIError should fail in 1 call & 0 sleeps, got calls={fatal_calls}, sleeps={sleeps}")

        sleeps.clear()
        tr_calls = 0

        async def fail_transient():
            nonlocal tr_calls
            tr_calls += 1
            if tr_calls < 4:
                ra = 0.35 if tr_calls == 2 else None
                raise retry.TransientAPIError(f"503 #{tr_calls}", retry_after=ra)
            return "ok"

        res_retry = await retry.retry_async(
            fail_transient,
            max_attempts=4,
            base_delay=0.05,
            max_delay=0.5,
            rng=random.Random(42),
            sleep_fn=record_sleep,
        )
        checks["retry_backoff"] = {"result": res_retry, "calls": tr_calls, "sleeps": [round(s, 4) for s in sleeps]}
        if res_retry != "ok" or len(sleeps) != 3:
            failures.append(f"expected 3 backoff sleeps and 'ok', got res={res_retry}, sleeps={sleeps}")
        else:
            # Attempt 1 delay in [0.025, 0.05]; Attempt 2 has retry_after=0.35; Attempt 3 exp=0.2 in [0.1, 0.2]
            if not (0.025 <= sleeps[0] <= 0.05):
                failures.append(f"attempt 1 backoff {sleeps[0]} outside [0.025, 0.05]")
            if sleeps[1] < 0.35 - 1e-6 or sleeps[1] > 0.5:
                failures.append(f"attempt 2 retry_after not respected: {sleeps[1]}")
            if not (0.10 <= sleeps[2] <= 0.20):
                failures.append(f"attempt 3 exponential backoff {sleeps[2]} outside [0.10, 0.20]")

        # 3. Full pipeline: bounded concurrency <= 3, preserved input order, isolated errors, accurate stats
        inflight = 0
        max_seen = 0
        per_item_attempts = {}

        async def transport(iid: int):
            nonlocal inflight, max_seen
            inflight += 1
            if inflight > max_seen:
                max_seen = inflight
            try:
                per_item_attempts[iid] = per_item_attempts.get(iid, 0) + 1
                await asyncio.sleep(0.015 if iid % 2 == 0 else 0.005)
                if iid == 5:
                    raise retry.FatalAPIError("404 not found")
                if iid in (3, 8) and per_item_attempts[iid] < 3:
                    raise retry.TransientAPIError("502 upstream")
                if iid == 11:
                    raise retry.TransientAPIError("503 exhausted")
                return {"id": iid, "val": iid * 10}
            finally:
                inflight -= 1

        ids = list(range(1, 16))
        noop_sleeps = []

        async def fast_sleep(_d):
            noop_sleeps.append(_d)

        try:
            out = await pipeline.run_pipeline(
                ids,
                transport,
                rate_per_sec=500.0,
                capacity=10.0,
                max_concurrency=3,
                max_attempts=3,
                base_delay=0.01,
                max_delay=0.1,
                rng=random.Random(7),
                sleep_fn=fast_sleep,
            )
            checks["pipeline"] = {
                "max_seen_concurrency": max_seen,
                "result_ids": [x.get("id") for x in out.get("results", []) if isinstance(x, dict)],
                "error_keys": sorted(out.get("errors", {}).keys()),
                "stats": out.get("stats"),
                "limiter_acquired": out.get("limiter_acquired"),
            }
            if max_seen > 3:
                failures.append(f"max_concurrency=3 violated: max_seen={max_seen}")
            expected_ids = [i for i in ids if i not in (5, 11)]
            got_ids = checks["pipeline"]["result_ids"]
            if got_ids != expected_ids:
                failures.append(f"result ordering/completeness mismatch: got={got_ids} expected={expected_ids}")
            if set(out.get("errors", {}).keys()) != {5, 11}:
                failures.append(f"errors keys mismatch: {out.get('errors')}")
            st = out.get("stats") or {}
            if st.get("succeeded") != len(expected_ids) or st.get("failed") != 2:
                failures.append(f"stats succeeded/failed mismatch: {st}")
            if st.get("attempts") != out.get("limiter_acquired"):
                failures.append(f"attempts ({st.get('attempts')}) != limiter_acquired ({out.get('limiter_acquired')})")
        except Exception as ex:
            failures.append(f"pipeline execution crashed: {type(ex).__name__}: {ex}")

    asyncio.run(_run_all())
    return {"passed": len(failures) == 0, "failures": failures, "checks": checks}


def selftest() -> int:
    here = os.path.dirname(os.path.realpath(__file__))
    with tempfile.TemporaryDirectory(prefix="bench1_selftest_") as tmp:
        starter_dst = os.path.join(tmp, "starter")
        ref_dst = os.path.join(tmp, "reference")
        shutil.copytree(os.path.join(here, "starter"), starter_dst)
        shutil.copytree(os.path.join(here, "reference"), ref_dst)

        res_bad = grade_repo(starter_dst)
        res_good = grade_repo(ref_dst)
        out = {"bench": "bench1_async_pipeline", "starter": res_bad, "reference": res_good}
        print(json.dumps(out, indent=2))
        ok = (not res_bad["passed"]) and res_good["passed"]
        return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(selftest())
    if not a.repo:
        ap.error("provide --repo or --selftest")
    res = grade_repo(a.repo)
    print(json.dumps(res, indent=2))
    sys.exit(0 if res["passed"] else 1)


if __name__ == "__main__":
    main()
