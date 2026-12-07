from __future__ import annotations

import json

import httpx
import pytest

from h3_studio.integrations.comfyui.client import ComfyUIClient, parse_event
from h3_studio.integrations.comfyui.errors import (
    ComfyUICancellationConflict,
    ComfyUIProtocolError,
    ComfyUISubmissionRejected,
)
from h3_studio.integrations.comfyui.types import CancellationResult, JobState


def make_http_client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler, base_url="http://comfy.test")


@pytest.mark.asyncio
async def test_health_parses_live_api_shape() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "system": {
                    "comfyui_version": "0.33.0",
                    "python_version": "3.10.18",
                    "pytorch_version": "2.9.1+cu130",
                    "comfy_package_versions": {"comfyui-frontend-package": "1.49.6"},
                },
                "devices": [
                    {
                        "name": "NVIDIA GeForce RTX 5080",
                        "type": "cuda",
                        "index": 0,
                        "vram_total": 16_000,
                        "vram_free": 2_000,
                    }
                ],
            },
        )

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient("http://comfy.test", http_client=http_client)

    health = await client.health()

    assert health.comfyui_version == "0.33.0"
    assert health.frontend_version == "1.49.6"
    assert health.devices[0].name == "NVIDIA GeForce RTX 5080"
    await http_client.aclose()


@pytest.mark.asyncio
async def test_submit_sends_api_workflow_and_returns_prompt_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/prompt"
        body = json.loads(request.content)
        assert body["prompt"] == {"10": {"class_type": "TestNode", "inputs": {}}}
        assert body["client_id"] == "studio-client"
        return httpx.Response(200, json={"prompt_id": "prompt-123", "number": 7})

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient("http://comfy.test", http_client=http_client)

    result = await client.submit(
        {"10": {"class_type": "TestNode", "inputs": {}}}, client_id="studio-client"
    )

    assert result.prompt_id == "prompt-123"
    assert result.queue_number == 7
    await http_client.aclose()


@pytest.mark.asyncio
async def test_submission_error_exposes_only_invalid_node_ids() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": {"message": "sensitive prompt must not escape"},
                "node_errors": {"138": {"errors": ["prompt text"]}},
            },
        )

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient("http://comfy.test", http_client=http_client)

    with pytest.raises(ComfyUISubmissionRejected) as error:
        await client.submit({"138": {"class_type": "Prompt", "inputs": {}}})

    assert error.value.node_error_ids == ("138",)
    assert "sensitive prompt" not in str(error.value)
    await http_client.aclose()


@pytest.mark.asyncio
async def test_history_discovers_video_and_latent_outputs() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/history/prompt-1"
        return httpx.Response(
            200,
            json={
                "prompt-1": {
                    "status": {"completed": True, "status_str": "success", "messages": []},
                    "outputs": {
                        "92": {
                            "images": [
                                {
                                    "filename": "clip_001.mp4",
                                    "subfolder": "video/H3",
                                    "type": "output",
                                    "format": "video/h264-mp4",
                                }
                            ]
                        },
                        "170": {
                            "latents": [
                                {
                                    "filename": "clip_00001.safetensors",
                                    "subfolder": "h3_longform_ref2va",
                                    "type": "output",
                                }
                            ]
                        },
                    },
                }
            },
        )

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient("http://comfy.test", http_client=http_client)

    result = await client.get_history("prompt-1")

    assert result.state is JobState.SUCCEEDED
    assert {(item.node_id, item.filename) for item in result.artifacts} == {
        ("92", "clip_001.mp4"),
        ("170", "clip_00001.safetensors"),
    }
    await http_client.aclose()


@pytest.mark.asyncio
async def test_find_job_by_client_id_recovers_pending_queue_job() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/queue":
            return httpx.Response(
                200,
                json={
                    "queue_running": [],
                    "queue_pending": [
                        [
                            7,
                            "prompt-pending",
                            {},
                            {"client_id": "h3-studio-job-1"},
                            [],
                        ]
                    ],
                },
            )

        if request.url.path == "/history":
            return httpx.Response(200, json={})

        raise AssertionError(f"unexpected request: {request.url.path}")

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient(
        "http://comfy.test",
        http_client=http_client,
    )

    result = await client.find_job_by_client_id("h3-studio-job-1")

    assert result is not None
    assert result.prompt_id == "prompt-pending"
    assert result.state is JobState.PENDING
    assert result.queue_number == 7

    await http_client.aclose()


@pytest.mark.asyncio
async def test_find_job_by_client_id_recovers_completed_history_job() -> None:
    history_record = {
        "prompt": [
            8,
            "prompt-history",
            {"92": {"class_type": "SaveVideo"}},
            {
                "client_id": "h3-studio-job-2",
                "create_time": 123456,
            },
            ["92"],
            {},
        ],
        "status": {
            "completed": True,
            "status_str": "success",
            "messages": [],
        },
        "outputs": {
            "92": {
                "images": [
                    {
                        "filename": "candidate_001.mp4",
                        "subfolder": "projects/demo/video",
                        "type": "output",
                    }
                ]
            }
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/queue":
            return httpx.Response(
                200,
                json={
                    "queue_running": [],
                    "queue_pending": [],
                },
            )

        if request.url.path == "/history":
            return httpx.Response(
                200,
                json={"prompt-history": history_record},
            )

        if request.url.path == "/history/prompt-history":
            return httpx.Response(
                200,
                json={"prompt-history": history_record},
            )

        raise AssertionError(f"unexpected request: {request.url.path}")

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient(
        "http://comfy.test",
        http_client=http_client,
    )

    result = await client.find_job_by_client_id("h3-studio-job-2")

    assert result is not None
    assert result.prompt_id == "prompt-history"
    assert result.state is JobState.SUCCEEDED
    assert [artifact.filename for artifact in result.artifacts] == ["candidate_001.mp4"]

    await http_client.aclose()


@pytest.mark.asyncio
async def test_find_job_by_client_id_returns_none_when_unresolved() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/queue":
            return httpx.Response(
                200,
                json={
                    "queue_running": [],
                    "queue_pending": [],
                },
            )

        if request.url.path == "/history":
            return httpx.Response(
                200,
                json={
                    "other-prompt": {
                        "prompt": [
                            1,
                            "other-prompt",
                            {},
                            {"client_id": "another-client"},
                            [],
                            {},
                        ],
                        "status": {
                            "completed": True,
                            "status_str": "success",
                            "messages": [],
                        },
                        "outputs": {},
                    }
                },
            )

        raise AssertionError(f"unexpected request: {request.url.path}")

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient(
        "http://comfy.test",
        http_client=http_client,
    )

    result = await client.find_job_by_client_id("h3-studio-missing")

    assert result is None

    await http_client.aclose()


@pytest.mark.asyncio
async def test_find_job_by_client_id_rejects_ambiguous_matches() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/queue":
            return httpx.Response(
                200,
                json={
                    "queue_running": [
                        [
                            1,
                            "prompt-running",
                            {},
                            {"client_id": "duplicate-client"},
                            [],
                        ]
                    ],
                    "queue_pending": [],
                },
            )

        if request.url.path == "/history":
            return httpx.Response(
                200,
                json={
                    "prompt-history": {
                        "prompt": [
                            2,
                            "prompt-history",
                            {},
                            {"client_id": "duplicate-client"},
                            [],
                            {},
                        ],
                        "status": {
                            "completed": True,
                            "status_str": "success",
                            "messages": [],
                        },
                        "outputs": {},
                    }
                },
            )

        raise AssertionError(f"unexpected request: {request.url.path}")

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient(
        "http://comfy.test",
        http_client=http_client,
    )

    with pytest.raises(
        ComfyUIProtocolError,
        match="multiple ComfyUI jobs share",
    ):
        await client.find_job_by_client_id("duplicate-client")

    await http_client.aclose()


@pytest.mark.asyncio
async def test_find_job_by_client_id_rejects_empty_client_id() -> None:
    async with ComfyUIClient("http://comfy.test") as client:
        with pytest.raises(
            ValueError,
            match="client_id must not be empty",
        ):
            await client.find_job_by_client_id("   ")


@pytest.mark.asyncio
async def test_pending_job_cancellation_deletes_only_requested_prompt() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "queue_running": [],
                    "queue_pending": [[5, "prompt-pending", {}, {"client_id": "studio"}, []]],
                },
            )
        return httpx.Response(200, json={})

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient("http://comfy.test", http_client=http_client)

    result = await client.cancel("prompt-pending")

    assert result is CancellationResult.REMOVED_PENDING
    assert json.loads(requests[-1].content) == {"delete": ["prompt-pending"]}
    await http_client.aclose()


@pytest.mark.asyncio
async def test_running_job_requires_explicit_interrupt_permission() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "queue_running": [[1, "prompt-running", {}, {"client_id": "studio"}, []]],
                "queue_pending": [],
            },
        )

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient("http://comfy.test", http_client=http_client)

    with pytest.raises(ComfyUICancellationConflict):
        await client.cancel("prompt-running")
    await http_client.aclose()


def test_websocket_progress_event_parser() -> None:
    event = parse_event(
        json.dumps(
            {
                "type": "progress",
                "data": {"prompt_id": "prompt-1", "node": "123", "value": 4, "max": 20},
            }
        )
    )

    assert event is not None
    assert event.event_type == "progress"
    assert event.prompt_id == "prompt-1"
    assert event.value == 4
    assert event.maximum == 20


def test_binary_websocket_preview_is_ignored() -> None:
    assert parse_event(b"preview-frame") is None


@pytest.mark.asyncio
async def test_submit_rejection_surfaces_top_level_comfyui_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": {
                    "type": "missing_node_type",
                    "message": (
                        "Node 'MarkdownNote' not found. The custom node may not be installed."
                    ),
                    "details": "Node ID '#116'",
                    "extra_info": {
                        "node_id": "116",
                        "class_type": "MarkdownNote",
                    },
                },
                "node_errors": {},
            },
        )

    http_client = make_http_client(httpx.MockTransport(handler))
    client = ComfyUIClient(
        "http://comfy.test",
        http_client=http_client,
    )

    with pytest.raises(
        ComfyUISubmissionRejected,
    ) as error:
        await client.submit(
            {
                "116": {
                    "class_type": "MarkdownNote",
                    "inputs": {},
                }
            }
        )

    assert error.value.status_code == 400
    assert error.value.node_error_ids == ()
    assert error.value.error_detail is not None
    assert "missing_node_type" in error.value.error_detail
    assert "node_id=116" in error.value.error_detail
    assert "class_type=MarkdownNote" in error.value.error_detail

    assert "missing_node_type" in str(error.value)
    assert "MarkdownNote" in str(error.value)

    await http_client.aclose()
