from __future__ import annotations

import asyncio

import pytest

from h3_studio.production.render_loop import run_render_worker_loop


@pytest.mark.asyncio
async def test_render_worker_loop_stops_cleanly() -> None:
    stop_event = asyncio.Event()
    task = asyncio.create_task(
        run_render_worker_loop(
            lambda: None,  # type: ignore[arg-type]
            object(),  # type: ignore[arg-type]
            interval_sec=60,
            sync_limit=1,
            stop_event=stop_event,
        )
    )
    await asyncio.sleep(0)
    stop_event.set()
    await asyncio.wait_for(task, timeout=1)
