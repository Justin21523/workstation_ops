from __future__ import annotations

import asyncio

import pytest

from h3_studio.integrations.runtime.resource_manager import (
    RuntimeBusyError,
    RuntimeResourceManager,
)


@pytest.mark.asyncio
async def test_runtime_lease_serializes_and_cleans_up() -> None:
    manager = RuntimeResourceManager()
    cleaned: list[str] = []

    async def cleanup() -> None:
        cleaned.append("done")

    async with manager.lease("llama.cpp", cleanup=cleanup) as lease:
        assert lease.resource == "llama.cpp"
        assert manager.active_resource == "llama.cpp"
        with pytest.raises(RuntimeBusyError):
            async with manager.lease("comfyui"):
                pass

    assert manager.active_resource is None
    assert cleaned == ["done"]


@pytest.mark.asyncio
async def test_runtime_lease_releases_after_failure() -> None:
    manager = RuntimeResourceManager()
    with pytest.raises(RuntimeError, match="boom"):
        async with manager.lease("comfyui"):
            raise RuntimeError("boom")
    await asyncio.sleep(0)
    assert manager.active_resource is None
