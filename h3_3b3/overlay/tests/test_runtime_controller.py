from __future__ import annotations

import pytest

from h3_studio.integrations.runtime.controller import RuntimeController, RuntimeMode
from h3_studio.integrations.runtime.resource_manager import RuntimeBusyError


@pytest.mark.asyncio
async def test_switch_to_llm_frees_comfyui_before_starting_llm() -> None:
    calls: list[str] = []

    async def action(name: str) -> None:
        calls.append(name)

    controller = RuntimeController(
        stop_llm=lambda: action("stop-llm"),
        start_llm=lambda: action("start-llm"),
        free_comfy=lambda: action("free-comfy"),
        load_comfy_models=lambda: action("load-comfy"),
    )

    await controller.switch_to_llm()

    assert controller.mode is RuntimeMode.LLM
    assert calls == ["free-comfy", "start-llm"]


@pytest.mark.asyncio
async def test_switch_to_render_stops_llm_before_loading_comfy() -> None:
    calls: list[str] = []

    async def action(name: str) -> None:
        calls.append(name)

    controller = RuntimeController(
        stop_llm=lambda: action("stop-llm"),
        start_llm=lambda: action("start-llm"),
        free_comfy=lambda: action("free-comfy"),
        load_comfy_models=lambda: action("load-comfy"),
    )

    await controller.switch_to_render()

    assert controller.mode is RuntimeMode.RENDER
    assert calls == ["stop-llm", "free-comfy", "load-comfy"]


@pytest.mark.asyncio
async def test_failed_switch_enters_unknown_and_releases_guard() -> None:
    async def fail() -> None:
        raise RuntimeError("failed")

    controller = RuntimeController(
        stop_llm=fail,
        start_llm=lambda: fail(),
        free_comfy=lambda: fail(),
        load_comfy_models=lambda: fail(),
    )

    with pytest.raises(RuntimeError, match="failed"):
        await controller.switch_to_render()
    assert controller.mode is RuntimeMode.UNKNOWN

    with pytest.raises(RuntimeError, match="failed"):
        await controller.switch_to_render()


@pytest.mark.asyncio
async def test_switch_guard_rejects_reentrant_call() -> None:
    entered = False
    controller: RuntimeController

    async def free_comfy() -> None:
        nonlocal entered
        entered = True
        with pytest.raises(RuntimeBusyError):
            await controller.switch_to_render()

    controller = RuntimeController(
        stop_llm=lambda: free_comfy(),
        start_llm=lambda: free_comfy(),
        free_comfy=free_comfy,
        load_comfy_models=lambda: free_comfy(),
    )
    await controller.switch_to_llm()
    assert entered
