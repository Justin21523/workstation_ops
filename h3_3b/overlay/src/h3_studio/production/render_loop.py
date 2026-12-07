from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.errors import ComfyUIError
from h3_studio.production.render_worker import process_render_cycle

logger = logging.getLogger(__name__)


async def run_render_worker_loop(
    session_factory: sessionmaker[Session],
    client: ComfyUIClient,
    *,
    interval_sec: float,
    sync_limit: int,
    stop_event: asyncio.Event,
    gpu_lease_path: Path | None = None,
    output_root: Path | None = None,
    evidence_root: Path | None = None,
    release_comfyui_memory_after_render: bool = True,
    comfyui_root: Path | None = None,
) -> None:
    """Run bounded render cycles until the application lifespan stops."""
    while not stop_event.is_set():
        try:
            await process_render_cycle(
                session_factory,
                client,
                sync_limit=sync_limit,
                gpu_lease_path=gpu_lease_path,
                output_root=output_root,
                evidence_root=evidence_root,
                release_comfyui_memory_after_sync=release_comfyui_memory_after_render,
                comfyui_root=comfyui_root,
            )
        except ComfyUIError:
            logger.warning("ComfyUI render worker tick unavailable", exc_info=True)
        except Exception:
            logger.exception("Unexpected render worker tick failure")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_sec)
        except TimeoutError:
            continue
