# backend/src/h3_studio/integrations/comfyui/client.py
from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from pydantic import ValidationError
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

from h3_studio.integrations.comfyui.errors import (
    ComfyUICancellationConflict,
    ComfyUIProtocolError,
    ComfyUISubmissionRejected,
    ComfyUITimeout,
    ComfyUIUnavailable,
)
from h3_studio.integrations.comfyui.types import (
    CancellationResult,
    ComfyUIDevice,
    ComfyUIEvent,
    ComfyUIHealth,
    JobResult,
    JobState,
    OutputArtifact,
    PromptSubmission,
    QueueItem,
    QueuePosition,
    QueueSnapshot,
)


class ComfyUIClient:
    """The sole adapter allowed to communicate with the ComfyUI HTTP/WS API."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_sec: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self._owns_http_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_sec),
        )

    async def __aenter__(self) -> ComfyUIClient:
        return self

    async def __aexit__(self, *_exc_info: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_http_client:
            await self._http.aclose()

    async def _request(
        self, method: str, path: str, *, json_payload: object | None = None
    ) -> httpx.Response:
        try:
            response = await self._http.request(method, path, json=json_payload)
        except httpx.TimeoutException as exc:
            raise ComfyUITimeout(f"ComfyUI request timed out: {method} {path}") from exc
        except httpx.RequestError as exc:
            raise ComfyUIUnavailable(f"ComfyUI is unavailable: {method} {path}") from exc
        return response

    @staticmethod
    def _json_object(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ComfyUIProtocolError("ComfyUI returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise ComfyUIProtocolError("ComfyUI response must be a JSON object")
        return payload

    async def health(self) -> ComfyUIHealth:
        response = await self._request("GET", "/system_stats")
        if response.status_code >= 400:
            raise ComfyUIUnavailable(f"ComfyUI health failed with HTTP {response.status_code}")
        payload = self._json_object(response)
        system = payload.get("system")
        devices = payload.get("devices", [])
        if not isinstance(system, dict) or not isinstance(devices, list):
            raise ComfyUIProtocolError("ComfyUI system_stats shape is invalid")
        try:
            return ComfyUIHealth(
                comfyui_version=str(system["comfyui_version"]),
                python_version=_optional_string(system.get("python_version")),
                pytorch_version=_optional_string(system.get("pytorch_version")),
                frontend_version=_frontend_version(system),
                devices=tuple(ComfyUIDevice.model_validate(item) for item in devices),
            )
        except (KeyError, ValidationError, TypeError) as exc:
            raise ComfyUIProtocolError("ComfyUI system_stats shape is invalid") from exc

    async def object_info(self, node_name: str) -> dict[str, Any]:
        """Fetch one installed node definition without treating it as a workflow contract."""

        if not node_name or "/" in node_name:
            raise ValueError("node_name must be a plain ComfyUI node name")
        response = await self._request("GET", f"/object_info/{node_name}")
        if response.status_code >= 400:
            raise ComfyUIUnavailable(f"ComfyUI object_info failed with HTTP {response.status_code}")
        return self._json_object(response)

    async def object_info_all(self) -> dict[str, Any]:
        """Fetch installed node metadata for offline prompt validation."""
        response = await self._request("GET", "/object_info")
        if response.status_code >= 400:
            raise ComfyUIUnavailable(f"ComfyUI object_info failed with HTTP {response.status_code}")
        return self._json_object(response)

    async def free_memory(self) -> None:
        """Ask ComfyUI to release loaded models before starting the LLM."""
        response = await self._request(
            "POST",
            "/free",
            json_payload={"unload_models": True, "free_memory": True},
        )
        if response.status_code >= 400:
            raise ComfyUIUnavailable(
                f"ComfyUI memory release failed with HTTP {response.status_code}"
            )

    async def submit(
        self,
        workflow: Mapping[str, Any],
        *,
        client_id: str | None = None,
        extra_data: Mapping[str, Any] | None = None,
    ) -> PromptSubmission:
        if not workflow:
            raise ValueError("workflow must not be empty")
        request_client_id = client_id or str(uuid.uuid4())
        body: dict[str, Any] = {"prompt": dict(workflow), "client_id": request_client_id}
        if extra_data:
            body["extra_data"] = dict(extra_data)
        response = await self._request("POST", "/prompt", json_payload=body)
        if response.status_code >= 400:
            node_error_ids = _extract_node_error_ids(response)
            error_detail = _extract_submission_error_detail(response)
            raise ComfyUISubmissionRejected(
                response.status_code,
                node_error_ids,
                error_detail,
            )
        payload = self._json_object(response)
        prompt_id = payload.get("prompt_id")
        if not isinstance(prompt_id, str) or not prompt_id:
            raise ComfyUIProtocolError("ComfyUI submission omitted prompt_id")
        node_errors = payload.get("node_errors")
        node_error_ids = tuple(sorted(node_errors)) if isinstance(node_errors, dict) else ()
        return PromptSubmission(
            prompt_id=prompt_id,
            queue_number=payload.get("number"),
            node_error_ids=node_error_ids,
        )

    async def get_queue(self) -> QueueSnapshot:
        response = await self._request("GET", "/queue")
        if response.status_code >= 400:
            raise ComfyUIUnavailable(f"ComfyUI queue failed with HTTP {response.status_code}")
        payload = self._json_object(response)
        return QueueSnapshot(
            running=_parse_queue_entries(payload.get("queue_running"), QueuePosition.RUNNING),
            pending=_parse_queue_entries(payload.get("queue_pending"), QueuePosition.PENDING),
        )

    async def find_job_by_client_id(
        self,
        client_id: str,
    ) -> JobResult | None:
        """
        Find the unique ComfyUI job associated with one submission client ID.

        Queue and history are both searched because an uncertain submission
        may still be pending/running or may already have completed.

        Returning None means only that current ComfyUI queue/history cannot
        prove the submission. It must never be interpreted as permission to
        submit the workflow again.
        """

        normalized_client_id = client_id.strip()
        if not normalized_client_id:
            raise ValueError("client_id must not be empty")

        matching_prompt_ids: set[str] = set()

        queue = await self.get_queue()
        for item in (*queue.running, *queue.pending):
            if item.client_id == normalized_client_id:
                matching_prompt_ids.add(item.prompt_id)

        response = await self._request("GET", "/history")
        if response.status_code >= 400:
            raise ComfyUIUnavailable(f"ComfyUI history failed with HTTP {response.status_code}")

        history = self._json_object(response)

        for prompt_id, record in history.items():
            record_client_id = _history_record_client_id(
                prompt_id,
                record,
            )
            if record_client_id == normalized_client_id:
                matching_prompt_ids.add(prompt_id)

        if len(matching_prompt_ids) > 1:
            raise ComfyUIProtocolError("multiple ComfyUI jobs share the same submission client id")

        if not matching_prompt_ids:
            return None

        prompt_id = next(iter(matching_prompt_ids))
        return await self.get_job(prompt_id)

    async def get_job(self, prompt_id: str) -> JobResult:
        queue = await self.get_queue()
        for item in queue.running:
            if item.prompt_id == prompt_id:
                return JobResult(
                    prompt_id=prompt_id,
                    state=JobState.RUNNING,
                    queue_number=item.queue_number,
                )
        for item in queue.pending:
            if item.prompt_id == prompt_id:
                return JobResult(
                    prompt_id=prompt_id,
                    state=JobState.PENDING,
                    queue_number=item.queue_number,
                )
        return await self.get_history(prompt_id)

    async def get_history(self, prompt_id: str) -> JobResult:
        response = await self._request("GET", f"/history/{prompt_id}")
        if response.status_code == 404:
            return JobResult(prompt_id=prompt_id, state=JobState.NOT_FOUND)
        if response.status_code >= 400:
            raise ComfyUIUnavailable(f"ComfyUI history failed with HTTP {response.status_code}")
        payload = self._json_object(response)
        record = payload.get(prompt_id)
        if record is None:
            return JobResult(prompt_id=prompt_id, state=JobState.NOT_FOUND)
        if not isinstance(record, dict):
            raise ComfyUIProtocolError("ComfyUI history record is invalid")
        status = record.get("status")
        if not isinstance(status, dict):
            raise ComfyUIProtocolError("ComfyUI history status is invalid")
        status_text = str(status.get("status_str", "")).lower()
        completed = bool(status.get("completed"))
        state = JobState.SUCCEEDED if completed and status_text == "success" else JobState.FAILED
        if not completed and status_text not in {"error", "failed"}:
            state = JobState.RUNNING
        return JobResult(
            prompt_id=prompt_id,
            state=state,
            artifacts=_extract_artifacts(record.get("outputs")),
            error_summary=_extract_error_summary(status) if state is JobState.FAILED else None,
        )

    async def wait_for_completion(
        self,
        prompt_id: str,
        *,
        poll_interval_sec: float = 1.0,
        timeout_sec: float | None = None,
    ) -> JobResult:
        if poll_interval_sec <= 0:
            raise ValueError("poll_interval_sec must be positive")
        timeout = timeout_sec if timeout_sec is not None else self.timeout_sec
        deadline = time.monotonic() + timeout
        missing_since: float | None = None
        while True:
            result = await self.get_job(prompt_id)
            if result.state in {JobState.SUCCEEDED, JobState.FAILED}:
                return result
            if result.state is JobState.NOT_FOUND:
                missing_since = missing_since or time.monotonic()
                if time.monotonic() - missing_since >= min(5.0, timeout):
                    return result
            else:
                missing_since = None
            if time.monotonic() >= deadline:
                raise ComfyUITimeout(f"ComfyUI job did not finish before timeout: {prompt_id}")
            await asyncio.sleep(poll_interval_sec)

    async def cancel(
        self, prompt_id: str, *, allow_interrupt_running: bool = False
    ) -> CancellationResult:
        queue = await self.get_queue()
        if any(item.prompt_id == prompt_id for item in queue.pending):
            response = await self._request("POST", "/queue", json_payload={"delete": [prompt_id]})
            if response.status_code >= 400:
                raise ComfyUIUnavailable(
                    f"ComfyUI pending cancellation failed with HTTP {response.status_code}"
                )
            return CancellationResult.REMOVED_PENDING
        if any(item.prompt_id == prompt_id for item in queue.running):
            if not allow_interrupt_running:
                raise ComfyUICancellationConflict(
                    "running cancellation requires explicit allow_interrupt_running"
                )
            if len(queue.running) != 1:
                raise ComfyUICancellationConflict(
                    "global ComfyUI interrupt is unsafe while multiple jobs are running"
                )
            response = await self._request("POST", "/interrupt")
            if response.status_code >= 400:
                raise ComfyUIUnavailable(
                    f"ComfyUI running cancellation failed with HTTP {response.status_code}"
                )
            return CancellationResult.INTERRUPTED_RUNNING
        history = await self.get_history(prompt_id)
        if history.state in {JobState.SUCCEEDED, JobState.FAILED}:
            return CancellationResult.ALREADY_FINISHED
        return CancellationResult.NOT_FOUND

    async def stream_events(self, client_id: str) -> AsyncIterator[ComfyUIEvent]:
        try:
            async with connect(
                self._websocket_url(client_id), open_timeout=self.timeout_sec
            ) as socket:
                async for raw_message in socket:
                    event = parse_event(raw_message)
                    if event is not None:
                        yield event
        except TimeoutError as exc:
            raise ComfyUITimeout("ComfyUI WebSocket connection timed out") from exc
        except (ConnectionClosed, InvalidHandshake, InvalidURI, OSError) as exc:
            raise ComfyUIUnavailable("ComfyUI WebSocket is unavailable") from exc

    def _websocket_url(self, client_id: str) -> str:
        parsed = urlsplit(self.base_url)
        scheme = "wss" if parsed.scheme == "https" else "ws"
        query = urlencode({"clientId": client_id})
        base_path = parsed.path.rstrip("/")
        return urlunsplit((scheme, parsed.netloc, f"{base_path}/ws", query, ""))


def parse_event(raw_message: str | bytes) -> ComfyUIEvent | None:
    if isinstance(raw_message, bytes):
        return None
    try:
        payload = json.loads(raw_message)
    except json.JSONDecodeError as exc:
        raise ComfyUIProtocolError("ComfyUI WebSocket event is invalid JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
        raise ComfyUIProtocolError("ComfyUI WebSocket event shape is invalid")
    data = payload.get("data", {})
    if not isinstance(data, dict):
        raise ComfyUIProtocolError("ComfyUI WebSocket event data is invalid")
    return ComfyUIEvent(
        event_type=payload["type"],
        prompt_id=_optional_string(data.get("prompt_id")),
        node_id=_optional_string(data.get("node")),
        value=_optional_float(data.get("value")),
        maximum=_optional_float(data.get("max")),
        data=data,
    )


def _history_record_client_id(
    prompt_id: str,
    record: object,
) -> str | None:
    """
    Extract the ComfyUI client ID retained in a completed history record.

    Native ComfyUI history stores the original queue tuple under "prompt":
    [queue_number, prompt_id, workflow, extra_data, ...].
    """

    if not isinstance(record, dict):
        raise ComfyUIProtocolError(f"ComfyUI history record is invalid: {prompt_id}")

    prompt = record.get("prompt")
    if not isinstance(prompt, (list, tuple)) or len(prompt) < 4:
        raise ComfyUIProtocolError(f"ComfyUI history prompt is invalid: {prompt_id}")

    stored_prompt_id = prompt[1]
    if stored_prompt_id != prompt_id:
        raise ComfyUIProtocolError(f"ComfyUI history prompt id is inconsistent: {prompt_id}")

    extra_data = prompt[3]
    if not isinstance(extra_data, dict):
        raise ComfyUIProtocolError(f"ComfyUI history extra_data is invalid: {prompt_id}")

    client_id = extra_data.get("client_id")
    if client_id is None:
        return None

    if not isinstance(client_id, str):
        raise ComfyUIProtocolError(f"ComfyUI history client_id is invalid: {prompt_id}")

    return client_id


def _parse_queue_entries(value: object, position: QueuePosition) -> tuple[QueueItem, ...]:
    if not isinstance(value, list):
        raise ComfyUIProtocolError("ComfyUI queue entry list is invalid")
    parsed: list[QueueItem] = []
    for entry in value:
        if not isinstance(entry, list) or len(entry) < 2 or not isinstance(entry[1], str):
            raise ComfyUIProtocolError("ComfyUI queue entry is invalid")
        extra_data = entry[3] if len(entry) > 3 and isinstance(entry[3], dict) else {}
        client_id = extra_data.get("client_id") if isinstance(extra_data, dict) else None
        parsed.append(
            QueueItem(
                prompt_id=entry[1],
                queue_number=entry[0] if isinstance(entry[0], (int, float)) else None,
                position=position,
                client_id=client_id if isinstance(client_id, str) else None,
            )
        )
    return tuple(parsed)


def _extract_artifacts(outputs: object) -> tuple[OutputArtifact, ...]:
    if not isinstance(outputs, dict):
        return ()
    artifacts: list[OutputArtifact] = []
    for node_id, node_outputs in outputs.items():
        if not isinstance(node_outputs, dict):
            continue
        for output_key, output_value in node_outputs.items():
            if not isinstance(output_value, list):
                continue
            for item in output_value:
                if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
                    continue
                known = {"filename", "subfolder", "type"}
                artifacts.append(
                    OutputArtifact(
                        node_id=str(node_id),
                        output_key=str(output_key),
                        filename=item["filename"],
                        subfolder=str(item.get("subfolder", "")),
                        storage_type=str(item.get("type", "output")),
                        metadata={key: value for key, value in item.items() if key not in known},
                    )
                )
    return tuple(artifacts)


def _extract_submission_error_detail(
    response: httpx.Response,
) -> str | None:
    """Extract a safe, concise top-level /prompt validation error."""

    try:
        payload = response.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None

    if not isinstance(payload, dict):
        return None

    error = payload.get("error")
    if not isinstance(error, dict):
        return None

    parts: list[str] = []

    error_type = error.get("type")
    if isinstance(error_type, str) and error_type.strip():
        parts.append(error_type.strip())

    extra_info = error.get("extra_info")
    if isinstance(extra_info, dict):
        node_id = extra_info.get("node_id")
        class_type = extra_info.get("class_type")

        if node_id is not None:
            parts.append(f"node_id={node_id}")

        if isinstance(class_type, str) and class_type.strip():
            parts.append(f"class_type={class_type.strip()}")

    if not parts:
        return None

    return "; ".join(parts)[:1000]


def _extract_node_error_ids(response: httpx.Response) -> tuple[str, ...]:
    try:
        payload = response.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return ()
    if not isinstance(payload, dict):
        return ()
    node_errors = payload.get("node_errors")
    return tuple(sorted(node_errors)) if isinstance(node_errors, dict) else ()


def _extract_error_summary(status: dict[str, Any]) -> str | None:
    messages = status.get("messages")
    if not isinstance(messages, list):
        return None
    for message in reversed(messages):
        if not isinstance(message, list) or len(message) < 2:
            continue
        payload = message[1]
        if not isinstance(payload, dict):
            continue
        text = payload.get("exception_message") or payload.get("error")
        if isinstance(text, str):
            return text[:1000]
    return None


def _frontend_version(system: dict[str, Any]) -> str | None:
    versions = system.get("comfy_package_versions")
    if not isinstance(versions, dict):
        return None
    return _optional_string(versions.get("comfyui-frontend-package"))


def _optional_string(value: object) -> str | None:
    return str(value) if value is not None else None


def _optional_float(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None
