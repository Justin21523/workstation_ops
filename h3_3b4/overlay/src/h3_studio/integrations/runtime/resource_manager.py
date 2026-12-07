from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NamedTuple


class RuntimeBusyError(RuntimeError):
    """Raised when an exclusive local runtime transition is already in progress."""

    pass


class TransitionHistoryEntry(NamedTuple):
    timestamp: str
    from_state: str
    to_state: str
    reason: str
    actor: str
    result: str
    duration: float
    error_summary: str | None


@dataclass(frozen=True, slots=True)
class RuntimeLease:
    resource: str


Cleanup = Callable[[], Awaitable[None]]
Recovery = Callable[[], Awaitable[bool]]


class RuntimeResourceManager:
    """Deterministic State Machine for GPU resources and AI runtime environments."""

    def __init__(self) -> None:
        self.state: str = "IDLE"
        self.owner: str = "NONE"
        self.transition_in_progress: bool = False
        self.last_transition_time: datetime = datetime.now()
        self.last_error: str | None = None
        self.history: list[dict[str, Any]] = []
        self._lock = asyncio.Lock()
        # Dual-GPU workstation: independent owner label per physical device
        # (PCI BDF -> owner). Informational and set only from the declared GPU
        # topology; it never gates a transition. ``state``/``owner`` above keep
        # their historical single-resource meaning for shared-GPU deployments.
        self.device_owners: dict[str, str] = {}

    def set_device_owners(self, owners: dict[str, str]) -> None:
        self.device_owners = dict(owners)

    @property
    def active_resource(self) -> str | None:
        return self.owner if self.owner != "NONE" else None

    @asynccontextmanager
    async def lease(
        self,
        resource: str,
        *,
        cleanup: Cleanup | None = None,
    ) -> AsyncIterator[RuntimeLease]:
        """Backward compatible context manager lease helper."""
        if self._lock.locked():
            raise RuntimeBusyError(f"runtime resource is busy: {self.active_resource or 'unknown'}")
        await self._lock.acquire()
        self.state = "PLANNING" if resource == "llama.cpp" else "RENDERING"
        self.owner = resource
        try:
            yield RuntimeLease(resource=resource)
        finally:
            try:
                if cleanup is not None:
                    await cleanup()
            finally:
                self.state = "IDLE"
                self.owner = "NONE"
                self._lock.release()

    def force_idle(self, *, reason: str, actor: str = "system") -> None:
        """Directly reconcile state/owner to IDLE/NONE (Batch K).

        Used only when there is no genuine live resource to release through
        the normal ``transition_to`` lifecycle -- e.g. a stale ``RENDER``
        ownership with no live RenderJob/ComfyUI prompt. This intentionally
        bypasses the async lock and ``transition_fn`` machinery since there
        is, by construction, no real external side effect to perform.
        """
        from_state = self.state
        self.state = "IDLE"
        self.owner = "NONE"
        self.last_error = None
        self.record_transition(
            from_state=from_state,
            to_state="IDLE",
            reason=reason,
            actor=actor,
            result="RECONCILED",
            duration=0.0,
            error_summary=None,
        )

    def record_transition(
        self,
        from_state: str,
        to_state: str,
        reason: str,
        actor: str,
        result: str,
        duration: float,
        error_summary: str | None,
    ) -> None:
        entry = {
            "timestamp": datetime.now().isoformat(),
            "from_state": from_state,
            "to_state": to_state,
            "reason": reason,
            "actor": actor,
            "result": result,
            "duration": round(duration, 3),
            "error_summary": error_summary,
        }
        self.history.append(entry)
        if len(self.history) > 5:
            self.history = self.history[-5:]

    async def transition_to(
        self,
        target_state: str,
        transition_fn: Any,
        *,
        reason: str = "operator_action",
        actor: str = "system",
        recover: Recovery | None = None,
    ) -> None:
        """Execute a resource transition synchronously serialized under an async lock."""
        if self.transition_in_progress:
            raise RuntimeBusyError("RESOURCE_TRANSITION_IN_PROGRESS")

        async with self._lock:
            # Double check inside lock
            if self.transition_in_progress:
                raise RuntimeBusyError("RESOURCE_TRANSITION_IN_PROGRESS")

            self.transition_in_progress = True
            from_state = self.state
            start_time = datetime.now()

            result = "FAILED"
            try:
                # Execute actual lifecycle transition steps
                await transition_fn()

                # Update status
                self.state = target_state
                if target_state in {"PREPARING_PLANNING", "LLM_READY", "PLANNING"}:
                    self.owner = "LLM"
                elif target_state in {"PREPARING_RENDER", "COMFYUI_READY", "RENDERING", "QC"}:
                    self.owner = "RENDER"
                elif target_state == "IDLE":
                    self.owner = "NONE"

                self.last_error = None
                result = "SUCCESS"
            except Exception as exc:
                self.last_error = str(exc)
                recovered = False
                if recover is not None:
                    try:
                        recovered = await recover()
                    except Exception as recovery_exc:
                        self.last_error = (
                            f"{self.last_error}; runtime recovery failed: {recovery_exc}"
                        )
                if recovered:
                    self.state = "IDLE"
                    self.owner = "NONE"
                    result = "RECOVERED"
                else:
                    self.state = "ERROR"
                    result = "FAILED"
                raise exc
            finally:
                self.transition_in_progress = False
                self.last_transition_time = datetime.now()
                duration = (self.last_transition_time - start_time).total_seconds()
                self.record_transition(
                    from_state=from_state,
                    to_state=self.state,
                    reason=reason,
                    actor=actor,
                    result=result,
                    duration=duration,
                    error_summary=self.last_error,
                )
