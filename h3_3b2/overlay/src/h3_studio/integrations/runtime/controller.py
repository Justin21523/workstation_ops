from __future__ import annotations

from collections.abc import Awaitable, Callable
from enum import StrEnum

from h3_studio.integrations.runtime.resource_manager import RuntimeBusyError


class RuntimeMode(StrEnum):
    IDLE = "IDLE"
    LLM = "LLM"
    RENDER = "RENDER"
    UNKNOWN = "UNKNOWN"


RuntimeAction = Callable[[], Awaitable[None]]


class RuntimeController:
    """Coordinate safe model switching without embedding shell commands."""

    def __init__(
        self,
        *,
        stop_llm: RuntimeAction,
        start_llm: RuntimeAction,
        free_comfy: RuntimeAction,
        load_comfy_models: RuntimeAction,
    ) -> None:
        self._stop_llm = stop_llm
        self._start_llm = start_llm
        self._free_comfy = free_comfy
        self._load_comfy_models = load_comfy_models
        self._switching = False
        self._mode = RuntimeMode.IDLE

    @property
    def mode(self) -> RuntimeMode:
        return self._mode

    @property
    def switching(self) -> bool:
        return self._switching

    async def switch_to_llm(self) -> None:
        await self._begin_switch()
        try:
            await self._free_comfy()
            await self._start_llm()
            self._mode = RuntimeMode.LLM
        except Exception:
            self._mode = RuntimeMode.UNKNOWN
            raise
        finally:
            self._switching = False

    async def switch_to_render(self) -> None:
        await self._begin_switch()
        try:
            await self._stop_llm()
            await self._free_comfy()
            await self._load_comfy_models()
            self._mode = RuntimeMode.RENDER
        except Exception:
            self._mode = RuntimeMode.UNKNOWN
            raise
        finally:
            self._switching = False

    async def release(self) -> None:
        await self._begin_switch()
        try:
            await self._stop_llm()
            await self._free_comfy()
            self._mode = RuntimeMode.IDLE
        except Exception:
            self._mode = RuntimeMode.UNKNOWN
            raise
        finally:
            self._switching = False

    async def _begin_switch(self) -> None:
        if self._switching:
            raise RuntimeBusyError("runtime mode switch is already in progress")
        self._switching = True
