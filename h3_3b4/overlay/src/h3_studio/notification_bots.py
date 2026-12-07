"""Optional inbound Telegram/Discord control adapters.

Both adapters call the same local notification action endpoint.  They never
touch candidates directly, so the API remains the authority for permissions,
checklists, state transitions, and idempotency.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime
from typing import Any

import httpx

from h3_studio.core.config import AppSettings
from h3_studio.notification_channels import compact_action_token, verify_action_token

logger = logging.getLogger(__name__)

_discord_runtime: dict[str, Any] = {
    "enabled": False,
    "gateway": "STOPPED",
    "last_ready_at": None,
    "last_error": None,
    "reconnect_count": 0,
    "last_interaction": None,
    "last_action_result": None,
    "reconciliation_status": "HEALTHY",
}


def discord_status() -> dict[str, Any]:
    """Return a small process-local status snapshot for desktop and Discord UI."""
    return dict(_discord_runtime)


def _api_url(settings: AppSettings, token: str) -> str:
    return f"http://{settings.api_host}:{settings.api_port}/api/v1/notifications/actions/{token}"


def _is_structured_reject_component(interaction_type: object, custom_id: str) -> bool:
    """Identify the reason selector before the generic component path."""

    return interaction_type == 3 and custom_id.startswith("h3:select_reject:")


async def _action(
    settings: AppSettings,
    token: str,
    action: str,
    *,
    source: str,
    actor_id: str | None = None,
    **values: Any,
) -> str:
    values.update(source=source, actor_id=actor_id)
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(_api_url(settings, token), json={"action": action, **values})
    except httpx.HTTPError:
        _discord_runtime["last_interaction"] = datetime.now().isoformat()
        _discord_runtime["last_action_result"] = "NETWORK_ERROR"
        return "Action could not reach H3 Studio. The decision was not applied; retry from Studio."
    if response.is_success:
        try:
            result = response.json()
        except (ValueError, TypeError):
            result = {}
        if action == "approve":
            decision = "Approved"
        elif action == "reject":
            decision = "Rejected"
        elif action == "reroll":
            decision = "Rerolled"
        elif action == "rewrite":
            decision = "Rewritten"
        elif action == "speaker_fix":
            decision = "Speaker Fix Applied"
        elif action in {"retry", "infrastructure_retry"}:
            decision = "Retry Initiated"
        else:
            decision = "Acknowledged"

        _discord_runtime["last_interaction"] = datetime.now().isoformat()
        _discord_runtime["last_action_result"] = decision

        if action in {"approve", "reject", "reroll", "rewrite", "speaker_fix"}:
            status_text = str(result.get("auto_status") or result.get("phase_b_status") or "QUEUED")
            if status_text == "EPISODE_COMPLETE":
                return f"{decision}. Canonical decision saved. Episode Complete: all clips approved."
            if status_text.startswith("FAILED"):
                return f"{decision}. Canonical decision saved. Next generation failed; use Retry Next Generation."
            return f"{decision}. Canonical decision saved. Next generation: {status_text}."
        if action in {"retry", "infrastructure_retry"}:
            return f"{decision}. Render retry job queued."
        return f"{decision}."
    try:
        detail = response.json().get("detail", response.text)
    except (ValueError, TypeError):
        detail = response.text
    _discord_runtime["last_interaction"] = datetime.now().isoformat()
    if isinstance(detail, dict):
        code = detail.get("error_code") or detail.get("code") or "ACTION_FAILED"
        _discord_runtime["last_action_result"] = f"REJECTED: {code}"
        return f"Action rejected: {code}. Open Studio for details."
    _discord_runtime["last_action_result"] = f"REJECTED: {str(detail)[:60]}"
    return f"Action rejected: {str(detail)[:240]}"


async def _discord_review_payload(settings: AppSettings) -> dict[str, Any]:
    """Build a Discord review response from the same durable notification queue as Studio."""
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(
                f"http://{settings.api_host}:{settings.api_port}/api/v1/notifications",
                params={"unread_only": "true"},
            )
    except httpx.HTTPError:
        return {"content": "H3 Studio notifications are temporarily unavailable.", "flags": 64}
    if not response.is_success:
        return {"content": "H3 Studio notifications are temporarily unavailable.", "flags": 64}
    notifications = response.json()
    if not notifications:
        return {
            "content": "H3 Studio bot is online. No pending reviews in the queue.",
            "flags": 64,
        }
    embeds: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    for item in notifications[:5]:
        notification_id = str(item.get("id", ""))
        target = item.get("target") if isinstance(item.get("target"), dict) else {}
        embeds.append(
            {
                "title": str(item.get("title", "H3 Studio review")),
                "description": str(item.get("body", "")),
                "color": 0x7587FF,
                "footer": {"text": f"Notification {notification_id}"},
            }
        )
        buttons: list[dict[str, Any]] = []
        actions = ("ack", "approve", "reject") if target.get("candidate_id") else ("ack",)
        for action in actions:
            token = compact_action_token(
                settings.notification_action_secret, notification_id=notification_id, action=action
            )
            buttons.append(
                {
                    "type": 2,
                    "style": 1 if action == "ack" else (3 if action == "approve" else 4),
                    "label": action.title(),
                    "custom_id": f"h3:{action}:{token}",
                }
            )
        rows.append({"type": 1, "components": buttons})
    candidates = [
        item.get("target", {}).get("candidate_id")
        for item in notifications
        if isinstance(item.get("target"), dict) and item["target"].get("candidate_id")
    ]
    if candidates:
        rows.append(
            {
                "type": 1,
                "components": [
                    {
                        "type": 3,
                        "custom_id": "h3:candidate-browser",
                        "placeholder": "Select a candidate to inspect",
                        "options": [
                            {
                                "label": f"Candidate {index + 1}",
                                "value": str(candidate),
                            }
                            for index, candidate in enumerate(candidates[:25])
                        ],
                    }
                ],
            }
        )
    return {"embeds": embeds, "components": rows}


async def _discord_candidate_payload(settings: AppSettings, candidate_id: str) -> dict[str, Any]:
    """Render a selected candidate using the shared review-card read model."""
    origin = f"http://{settings.api_host}:{settings.api_port}"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(
                f"{origin}/api/v1/review/candidates/{candidate_id}/review-card"
            )
            if not response.is_success:
                return {"content": "Candidate is no longer available.", "flags": 64}
            card = response.json()
    except (httpx.HTTPError, ValueError):
        return {"content": "Candidate data is temporarily unavailable.", "flags": 64}
    candidate = card.get("candidate", {})
    episode = card.get("episode", {})
    clip = card.get("clip", {})
    latent = card.get("latent", {})
    qc = card.get("qc", {})
    failures = qc.get("critical_failures", qc.get("failures", []))
    warnings = qc.get("warnings", [])
    embed = {
        "title": (
            f"Episode {episode.get('episode_number', '?')} · "
            f"Clip {clip.get('clip_index', '?')} · "
            f"Candidate {candidate.get('candidate_number', '?')}"
        ),
        "description": "Selected candidate review",
        "color": 0x43B581 if card.get("canonical") else 0x7587FF,
        "fields": [
            {"name": "Status", "value": str(candidate.get("status", "UNKNOWN")), "inline": True},
            {
                "name": "Canonical",
                "value": "YES" if card.get("canonical") else "NO",
                "inline": True,
            },
            {
                "name": "Expected speaker",
                "value": (
                    f"{clip.get('expected_first_speaker') or '?'} → "
                    f"{clip.get('expected_last_speaker') or '?'}"
                ),
                "inline": True,
            },
            {
                "name": "Actual speaker",
                "value": (
                    f"{clip.get('actual_first_speaker') or '?'} → "
                    f"{clip.get('actual_last_speaker') or '?'}"
                ),
                "inline": True,
            },
            {"name": "Seed", "value": str(candidate.get("seed") or "—"), "inline": True},
            {
                "name": "Latent",
                "value": (
                    f"{latent.get('workflow_mode', '?')} · "
                    f"prev={latent.get('previous_clip_index', '—')}"
                ),
                "inline": True,
            },
            {
                "name": "QC",
                "value": (
                    f"failures={len(failures) if isinstance(failures, list) else 0}, "
                    f"warnings={len(warnings) if isinstance(warnings, list) else 0}"
                ),
                "inline": True,
            },
        ],
        "footer": {
            "text": "Use the original review notification for video upload and decision actions."
        },
    }
    return {
        "embeds": [embed],
        "components": [
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 2,
                        "label": "Compare candidates",
                        "custom_id": f"h3:compare:{clip.get('id', '')}",
                    }
                ],
            }
        ],
        "flags": 64,
    }


async def _discord_compare_payload(settings: AppSettings, clip_id: str) -> dict[str, Any]:
    """Render a compact side-by-side candidate comparison card."""
    origin = f"http://{settings.api_host}:{settings.api_port}"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(f"{origin}/api/v1/review/clips/{clip_id}/compare")
            if not response.is_success:
                return {"content": "Clip comparison is no longer available.", "flags": 64}
            comparison = response.json()
    except (httpx.HTTPError, ValueError):
        return {"content": "Clip comparison is temporarily unavailable.", "flags": 64}
    canonical_id = str(comparison.get("canonical_candidate_id") or "")
    embeds: list[dict[str, Any]] = []
    for item in comparison.get("candidates", [])[:10]:
        candidate_id = str(item.get("id", ""))
        prompt = str(item.get("prompt") or "")
        output = (
            item.get("output_metadata") if isinstance(item.get("output_metadata"), dict) else {}
        )
        quality = item.get("quality_gate") if isinstance(item.get("quality_gate"), dict) else {}
        advanced = item.get("advanced_qc") if isinstance(item.get("advanced_qc"), dict) else {}
        jobs = item.get("render_jobs") if isinstance(item.get("render_jobs"), list) else []
        failure_count = (
            len(quality.get("failures", [])) if isinstance(quality.get("failures"), list) else 0
        )
        advanced_status = str(advanced.get("status") or "NOT_RUN")
        embeds.append(
            {
                "title": f"Candidate {item.get('candidate_number', '?')}",
                "color": 0x43B581 if candidate_id == canonical_id else 0x7587FF,
                "fields": [
                    {"name": "Status", "value": str(item.get("status", "UNKNOWN")), "inline": True},
                    {
                        "name": "Canonical",
                        "value": "YES" if candidate_id == canonical_id else "NO",
                        "inline": True,
                    },
                    {"name": "Seed", "value": str(item.get("seed") or "—"), "inline": True},
                    {
                        "name": "Prompt hash",
                        "value": (
                            hashlib.sha256(prompt.encode()).hexdigest()[:16] if prompt else "—"
                        ),
                        "inline": True,
                    },
                    {
                        "name": "Workflow",
                        "value": (
                            f"{item.get('workflow_profile_id') or '?'} / "
                            f"v{item.get('workflow_profile_version') or '?'}"
                        ),
                        "inline": True,
                    },
                    {
                        "name": "Media",
                        "value": (
                            f"{output.get('width', '?')}x{output.get('height', '?')} · "
                            f"{output.get('fps', '?')} fps · {output.get('audio_codec', '?')}"
                        ),
                        "inline": True,
                    },
                    {
                        "name": "QC",
                        "value": (
                            f"{failure_count} deterministic failures · "
                            f"model={advanced_status} · {len(jobs)} render jobs"
                        ),
                        "inline": False,
                    },
                ],
            }
        )
    if not embeds:
        return {"content": "No candidates exist for this clip.", "flags": 64}
    return {"content": "Candidate comparison", "embeds": embeds, "flags": 64}


async def _discord_post_compare_videos(settings: AppSettings, clip_id: str) -> str:
    """Upload each small candidate preview as a separate Discord video message."""
    origin = f"http://{settings.api_host}:{settings.api_port}"
    async with httpx.AsyncClient(timeout=60) as client:
        comparison = await client.get(f"{origin}/api/v1/review/clips/{clip_id}/compare")
        comparison.raise_for_status()
        candidates = comparison.json().get("candidates", [])
        uploaded = 0
        skipped = 0
        for item in candidates[:10]:
            candidate_id = str(item.get("id", ""))
            card_response = await client.get(
                f"{origin}/api/v1/review/candidates/{candidate_id}/review-card"
            )
            if not card_response.is_success:
                skipped += 1
                continue
            card = card_response.json()
            media_url = card.get("media", {}).get("rendered_video_url")
            if not media_url:
                skipped += 1
                continue
            media_response = await client.get(f"{origin}{media_url}")
            if (
                not media_response.is_success
                or len(media_response.content) > settings.discord_max_upload_bytes
            ):
                skipped += 1
                continue
            payload = {
                "content": (
                    f"Candidate {item.get('candidate_number', '?')} · "
                    f"{item.get('status', 'UNKNOWN')} · seed={item.get('seed') or '—'}"
                )
            }
            response = await client.post(
                f"https://discord.com/api/v10/channels/{settings.discord_channel_id}/messages",
                headers={"Authorization": f"Bot {settings.discord_bot_token}"},
                data={"payload_json": json.dumps(payload)},
                files={
                    "files[0]": (
                        f"candidate_{item.get('candidate_number', 'unknown')}.mp4",
                        media_response.content,
                        "video/mp4",
                    )
                },
            )
            if response.is_success:
                uploaded += 1
            else:
                skipped += 1
    return f"Comparison posted: {uploaded} video(s) uploaded, {skipped} unavailable or oversized."


async def _discord_status_payload(settings: AppSettings) -> dict[str, Any]:
    """Build the remote status card from the same health APIs used by Tauri."""
    origin = f"http://{settings.api_host}:{settings.api_port}"
    endpoints = {
        "runtime": f"{origin}/api/v1/runtime/status",
        "backend": f"{origin}/api/v1/backends/discord/status",
        "app": f"{origin}/api/v1/health",
        "llm": f"{origin}/api/v1/planning/llm/health",
        "reviews": f"{origin}/api/v1/notifications/unread-count",
    }
    results: dict[str, Any] = {}
    async with httpx.AsyncClient(timeout=10) as client:
        for key, url in endpoints.items():
            try:
                response = await client.get(url)
                results[key] = response.json() if response.is_success else None
            except (httpx.HTTPError, ValueError):
                results[key] = None
    runtime = results.get("runtime") or {}
    backend = results.get("backend") or {}
    llm = results.get("llm") or {}
    reviews = results.get("reviews") or {}

    def value(item: dict[str, Any], key: str, fallback: str = "unknown") -> str:
        raw = item.get(key, fallback)
        return str(raw if raw is not None else fallback)

    app_ok = value(results.get("app") or {}, "status", "error") == "ok"
    embed = {
        "title": "H3 Studio Status",
        "color": 0x7587FF if app_ok else 0xD9534F,
        "fields": [
            {"name": "Discord Gateway", "value": value(backend, "gateway"), "inline": True},
            {"name": "Backend", "value": value(results.get("app") or {}, "status"), "inline": True},
            {"name": "Runtime", "value": value(runtime, "mode"), "inline": True},
            {"name": "LLM", "value": value(llm, "status"), "inline": True},
            {"name": "ComfyUI", "value": value(runtime, "comfyui_available"), "inline": True},
            {"name": "Pending reviews", "value": value(reviews, "count", "0"), "inline": True},
            {"name": "GPU", "value": value(runtime, "gpu", "not reported"), "inline": False},
        ],
        "footer": {"text": "H3 Studio · /h3-status"},
    }
    return {"embeds": [embed], "flags": 64}


async def _discord_runtime_payload(settings: AppSettings) -> dict[str, Any]:
    origin = f"http://{settings.api_host}:{settings.api_port}"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{origin}/api/v1/runtime/status")
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError):
        return {"content": "Runtime status is temporarily unavailable.", "flags": 64}
    gpu = data.get("gpu") or {}
    embed = {
        "title": "H3 Studio Runtime",
        "color": 0x7587FF,
        "fields": [
            {"name": "Mode", "value": str(data.get("mode", "UNKNOWN")), "inline": True},
            {"name": "Switching", "value": str(data.get("switching", False)), "inline": True},
            {
                "name": "Active resource",
                "value": str(data.get("active_resource") or "—"),
                "inline": True,
            },
            {"name": "LLM", "value": str(data.get("llm_available")), "inline": True},
            {"name": "ComfyUI", "value": str(data.get("comfyui_available")), "inline": True},
            {"name": "GPU", "value": str(gpu) if gpu else "not reported", "inline": False},
        ],
    }
    return {
        "embeds": [embed],
        "components": [
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 2,
                        "label": "Release GPU",
                        "custom_id": "h3:runtime-release-confirm",
                    }
                ],
            }
        ],
        "flags": 64,
    }


async def _discord_queue_payload(settings: AppSettings) -> dict[str, Any]:
    origin = f"http://{settings.api_host}:{settings.api_port}"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{origin}/api/v1/pipeline/queue")
            response.raise_for_status()
            jobs = response.json()
    except (httpx.HTTPError, ValueError):
        return {"content": "Render queue is temporarily unavailable.", "flags": 64}
    if not jobs:
        return {"content": "Render queue is empty.", "flags": 64}
    embeds = []
    components = []
    for job in jobs[:10]:
        job_id = str(job.get("render_job_id", ""))
        embeds.append(
            {
                "title": f"Clip {job.get('clip_index')} · Candidate {job.get('candidate_number')}",
                "color": 0xF0AD4E if job.get("paused") else 0x7587FF,
                "fields": [
                    {"name": "Render", "value": str(job.get("render_status")), "inline": True},
                    {
                        "name": "Progress",
                        "value": f"{float(job.get('progress', 0)) * 100:.0f}%",
                        "inline": True,
                    },
                    {"name": "Paused", "value": str(bool(job.get("paused"))), "inline": True},
                ],
            }
        )
        if job.get("render_status") == "QUEUED":
            operation = "resume" if job.get("paused") else "pause"
            components.append(
                {
                    "type": 1,
                    "components": [
                        {
                            "type": 2,
                            "style": 2,
                            "label": operation.title(),
                            "custom_id": f"h3:queue-{operation}:{job_id}",
                        },
                        {
                            "type": 2,
                            "style": 4,
                            "label": "Cancel",
                            "custom_id": f"h3:queue-cancel-confirm:{job_id}",
                        },
                    ],
                }
            )
    return {"embeds": embeds, "components": components, "flags": 64}


async def _discord_audit_payload(settings: AppSettings, notification_id: str) -> dict[str, Any]:
    origin = f"http://{settings.api_host}:{settings.api_port}"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{origin}/api/v1/notifications/{notification_id}/audit")
            if not response.is_success:
                return {"content": "Notification audit is unavailable.", "flags": 64}
            audits = response.json()
    except (httpx.HTTPError, ValueError):
        return {"content": "Notification audit is temporarily unavailable.", "flags": 64}
    if not audits:
        return {"content": "No audit records for this notification.", "flags": 64}
    lines = [
        f"{item.get('created_at', '?')} · {item.get('action', '?')} · "
        f"{item.get('outcome', '?')} · actor={item.get('actor_id') or 'desktop'}"
        for item in audits[-15:]
    ]
    return {
        "embeds": [
            {
                "title": "H3 Studio Audit History",
                "description": "\n".join(lines)[:4000],
                "color": 0x7587FF,
                "footer": {"text": f"Notification {notification_id}"},
            }
        ],
        "flags": 64,
    }


async def _discord_runtime_action(settings: AppSettings, actor_id: str) -> str:
    origin = f"http://{settings.api_host}:{settings.api_port}"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{origin}/api/v1/runtime/release",
                headers={"x-h3-source": "DISCORD", "x-h3-actor-id": actor_id},
            )
            if response.is_success:
                return "GPU release requested; runtime switched to IDLE."
            return f"GPU release rejected: {response.text[:180]}"
    except (httpx.HTTPError, ValueError) as exc:
        return f"GPU release failed: {exc}"


async def _discord_queue_action(
    settings: AppSettings, operation: str, job_id: str, actor_id: str
) -> str:
    origin = f"http://{settings.api_host}:{settings.api_port}"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{origin}/api/v1/pipeline/render-jobs/{job_id}/{operation}",
                headers={"x-h3-source": "DISCORD", "x-h3-actor-id": actor_id},
            )
            if response.is_success:
                return f"Queue job {operation} accepted."
            return f"Queue action rejected: {response.text[:180]}"
    except httpx.HTTPError as exc:
        return f"Queue action failed: {exc}"


async def _discord_recovery_payload(settings: AppSettings) -> dict[str, Any]:
    origin = f"http://{settings.api_host}:{settings.api_port}"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{origin}/api/v1/recovery/status")
            response.raise_for_status()
            jobs = response.json()
    except (httpx.HTTPError, ValueError):
        return {"content": "Recovery status is temporarily unavailable.", "flags": 64}
    if not jobs:
        return {"content": "No interrupted or uncertain recovery jobs.", "flags": 64}
    embeds = []
    components = []
    for job in jobs[:10]:
        embeds.append(
            {
                "title": f"Recovery job {str(job.get('render_job_id', ''))[:8]}",
                "color": 0xD9534F,
                "fields": [
                    {
                        "name": "Render job",
                        "value": str(job.get("render_job_status")),
                        "inline": True,
                    },
                    {
                        "name": "Candidate",
                        "value": str(job.get("candidate_status")),
                        "inline": True,
                    },
                    {
                        "name": "External ID",
                        "value": str(job.get("external_job_id") or "—"),
                        "inline": True,
                    },
                    {
                        "name": "Outcome",
                        "value": str(job.get("recovery_outcome") or "UNCERTAIN"),
                        "inline": True,
                    },
                ],
            }
        )
        job_id = str(job.get("render_job_id", ""))
        components.append(
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 1,
                        "label": "Recheck",
                        "custom_id": f"h3:recheck:{job_id}",
                    },
                    {
                        "type": 2,
                        "style": 4,
                        "label": "Abort",
                        "custom_id": f"h3:abort-confirm:{job_id}",
                    },
                ],
            }
        )
    return {"embeds": embeds, "components": components, "flags": 64}


async def _discord_recovery_action(
    settings: AppSettings, action: str, render_job_id: str, actor_id: str
) -> str:
    origin = f"http://{settings.api_host}:{settings.api_port}"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{origin}/api/v1/recovery/render-jobs/{render_job_id}/{action}",
                headers={"x-h3-source": "DISCORD", "x-h3-actor-id": actor_id},
            )
            if response.is_success:
                result = response.json()
                return f"Recovery action {action}: {result.get('outcome', 'completed')}"
            return f"Recovery action rejected: {response.text[:180]}"
    except (httpx.HTTPError, ValueError) as exc:
        return f"Recovery action failed: {exc}"


def _parse_command(text: str) -> tuple[str, str, str | None] | None:
    parts = text.strip().split(maxsplit=2)
    if len(parts) < 2 or parts[0].lower() not in {"/approve", "/reject", "/ack"}:
        return None
    return parts[0].lower()[1:], parts[1], parts[2] if len(parts) == 3 else None


async def run_telegram_bot(settings: AppSettings, stop_event: asyncio.Event) -> None:
    if not settings.telegram_enabled or not settings.telegram_bot_token:
        return
    offset = 0
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}"
    async with httpx.AsyncClient(timeout=35) as client:
        while not stop_event.is_set():
            response = await client.get(
                f"{url}/getUpdates", params={"timeout": 25, "offset": offset}
            )
            response.raise_for_status()
            updates = response.json().get("result", [])
            for update in updates:
                offset = max(offset, int(update["update_id"]) + 1)
                callback = update.get("callback_query")
                message = update.get("message")
                chat_id = str(
                    (callback or message or {})
                    .get("message", message or {})
                    .get("chat", {})
                    .get("id", "")
                )
                if chat_id not in settings.telegram_allowed_chat_ids:
                    continue
                if callback:
                    token = str(callback.get("data", ""))
                    try:
                        action = str(
                            verify_action_token(settings.notification_action_secret, token)[
                                "action"
                            ]
                        )
                    except ValueError:
                        continue
                    # The signed token carries the authoritative action.  Only
                    # ACK is safe as a one-click operation; approve/reject
                    # require the explicit checklist command below.
                    if action == "ack":
                        reply = await _action(
                            settings, token, "ack", source="TELEGRAM", actor_id=chat_id
                        )
                    else:
                        reply = (
                            "Use /approve TOKEN ENDING_JSON CHECKLIST_JSON or /reject TOKEN REASON."
                        )
                    await client.post(
                        f"{url}/answerCallbackQuery",
                        json={"callback_query_id": callback["id"], "text": reply[:190]},
                    )
                elif message and isinstance(message.get("text"), str):
                    command = _parse_command(message["text"])
                    if command is None:
                        continue
                    action, token, argument = command
                    values: dict[str, Any] = {}
                    if action == "reject":
                        values["reason"] = argument or "Rejected from Telegram review"
                    elif action == "approve":
                        if not argument:
                            continue
                        try:
                            ending, checklist = argument.split(maxsplit=1)
                            values["actual_ending_state"] = json.loads(ending)
                            values["checklist"] = json.loads(checklist)
                        except (ValueError, json.JSONDecodeError):
                            continue
                    reply = await _action(
                        settings,
                        token,
                        action,
                        source="TELEGRAM",
                        actor_id=chat_id,
                        **values,
                    )
                    await client.post(
                        f"{url}/sendMessage", json={"chat_id": chat_id, "text": reply}
                    )


async def _run_discord_session(settings: AppSettings, stop_event: asyncio.Event) -> None:
    """Handle Discord buttons and review modals through the shared API."""
    if not settings.discord_enabled or not settings.discord_bot_token:
        _discord_runtime.update(enabled=False, gateway="DISABLED")
        return
    import websockets

    async with httpx.AsyncClient(timeout=15) as client:
        gateway_response = await client.get(
            "https://discord.com/api/v10/gateway/bot",
            headers={"Authorization": f"Bot {settings.discord_bot_token}"},
        )
        gateway_response.raise_for_status()
        gateway = gateway_response.json()["url"]
        if settings.discord_application_id and settings.discord_guild_id:
            await client.put(
                f"https://discord.com/api/v10/applications/{settings.discord_application_id}"
                f"/guilds/{settings.discord_guild_id}/commands",
                headers={"Authorization": f"Bot {settings.discord_bot_token}"},
                json=[
                    {
                        "name": "h3-review",
                        "description": "Show H3 Production Studio review instructions",
                    },
                    {
                        "name": "h3-status",
                        "description": "Show H3 Production Studio runtime status",
                    },
                    {
                        "name": "h3-runtime",
                        "description": "Show H3 Studio GPU runtime status",
                    },
                    {
                        "name": "h3-recovery",
                        "description": "Show interrupted and uncertain render jobs",
                    },
                    {
                        "name": "h3-queue",
                        "description": "Show and control the render queue",
                    },
                    {
                        "name": "h3-audit",
                        "description": "Show notification action audit history",
                        "options": [
                            {
                                "name": "notification_id",
                                "description": "Notification UUID",
                                "type": 3,
                                "required": True,
                            }
                        ],
                    },
                ],
            )
    async with websockets.connect(f"{gateway}?v=10&encoding=json") as socket:
        _discord_runtime.update(enabled=True, gateway="CONNECTING", last_error=None)
        hello = json.loads(await socket.recv())
        interval = float(hello["d"]["heartbeat_interval"]) / 1000
        await socket.send(
            json.dumps(
                {
                    "op": 2,
                    "d": {
                        "token": settings.discord_bot_token,
                        "intents": 1,
                        "properties": {
                            "os": "linux",
                            "browser": "h3-studio",
                            "device": "h3-studio",
                        },
                    },
                }
            )
        )
        receive_task = asyncio.create_task(socket.recv())
        while not stop_event.is_set():
            stop_task = asyncio.create_task(stop_event.wait())
            done, _ = await asyncio.wait(
                {receive_task, stop_task},
                timeout=interval,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if stop_task in done:
                receive_task.cancel()
                await asyncio.gather(receive_task, return_exceptions=True)
                break
            stop_task.cancel()
            await asyncio.gather(stop_task, return_exceptions=True)
            if receive_task not in done:
                await socket.send(json.dumps({"op": 1, "d": None}))
                continue
            try:
                raw = receive_task.result()
            except websockets.exceptions.ConnectionClosedOK:
                # Discord can close a gateway normally during restart or
                # shutdown.  Treat it as a reconnect signal, not an
                # unhandled background-task exception.
                await asyncio.gather(receive_task, return_exceptions=True)
                break
            receive_task = asyncio.create_task(socket.recv())
            event = json.loads(raw)
            if event.get("op") == 11:
                continue
            if event.get("t") == "READY":
                _discord_runtime.update(
                    enabled=True,
                    gateway="READY",
                    last_ready_at=asyncio.get_running_loop().time(),
                    last_error=None,
                )
                logger.info("Discord gateway ready for configured guild")
                continue
            if event.get("t") != "INTERACTION_CREATE":
                continue
            data = event.get("d", {})
            user_id = str(data.get("member", {}).get("user", data.get("user", {})).get("id", ""))
            if not _discord_interaction_allowed(settings, data, user_id):
                continue
            custom_id = str(data.get("data", {}).get("custom_id", ""))
            interaction_type = data.get("type")
            # The bot token may be shared with another client: application
            # commands that are not ours are answered there, not here.
            command = str(data.get("data", {}).get("name", ""))
            if interaction_type == 2 and not command.startswith("h3-"):
                continue
            if interaction_type == 2:
                callback_url = (
                    f"https://discord.com/api/v10/interactions/{data['id']}"
                    f"/{data['token']}/callback"
                )
                # Replies are visible to the channel; the audit history carries
                # actor ids and stays private to the caller.
                private = command == "h3-audit"
                async with httpx.AsyncClient(timeout=15) as client:
                    callback = await client.post(
                        callback_url,
                        json={"type": 5, "data": {"flags": 64}} if private else {"type": 5},
                    )
                    callback.raise_for_status()
                    command_name = str(data.get("data", {}).get("name", ""))
                    command_options = data.get("data", {}).get("options", [])
                    notification_id = (
                        str(command_options[0].get("value"))
                        if command_options and isinstance(command_options[0], dict)
                        else ""
                    )
                    payload = (
                        await _discord_status_payload(settings)
                        if command_name == "h3-status"
                        else await _discord_runtime_payload(settings)
                        if command_name == "h3-runtime"
                        else await _discord_recovery_payload(settings)
                        if command_name == "h3-recovery"
                        else await _discord_audit_payload(settings, notification_id)
                        if command_name == "h3-audit"
                        else await _discord_queue_payload(settings)
                        if command_name == "h3-queue"
                        else await _discord_review_payload(settings)
                    )
                    if not private:
                        payload = {key: value for key, value in payload.items() if key != "flags"}
                    await client.post(
                        f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}"
                        f"/{data['token']}",
                        json=payload,
                    )
                continue
            # A rejection button opens the structured reason selector.  The
            # selector callback is also a Discord component interaction, but
            # it must be handled by the review-command path below.  Keep it
            # out of the generic component branch: treating
            # ``select_reject`` as an action would fail token verification
            # (the signed action is ``reject``) and silently drop the reason.
            elif _is_structured_reject_component(interaction_type, custom_id):
                int_received_at = datetime.now()
                token = custom_id.split(":", 2)[2]
                values = data.get("data", {}).get("values", ["OTHER"])
                reason_values = [str(value) for value in values] or ["OTHER"]

                # ACK before invoking the shared review service.  It may
                # enqueue Phase B and therefore must never run before the
                # Discord interaction is acknowledged.
                ack_attempted_at = datetime.now()
                async with httpx.AsyncClient(timeout=10) as client:
                    ack_response = await client.post(
                        f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                        json={"type": 6},
                    )
                    ack_response.raise_for_status()
                ack_at = datetime.now()
                ack_latency_ms = (ack_at - int_received_at).total_seconds() * 1000.0
                logger.info(
                    "Discord ACK sent for structured reject; latency: %.2f ms",
                    ack_latency_ms,
                )

                reply = await _action(
                    settings,
                    token,
                    "reject",
                    source="DISCORD",
                    actor_id=user_id,
                    reasons=reason_values,
                    interaction_id=str(data["id"]),
                    ack_attempted_at=ack_attempted_at.isoformat(),
                    ack_completed_at=ack_at.isoformat(),
                    ack_http_status=ack_response.status_code,
                    ack_latency_ms=ack_latency_ms,
                )
                async with httpx.AsyncClient(timeout=15) as client:
                    follow_up = await client.post(
                        f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}/{data['token']}",
                        json={"content": reply, "flags": 64},
                    )
                    follow_up.raise_for_status()
            elif interaction_type == 3 and custom_id.startswith("h3:"):
                if custom_id == "h3:candidate-browser":
                    values = data.get("data", {}).get("values", [])
                    if not values:
                        continue
                    response_payload = {
                        "type": 7,
                        "data": await _discord_candidate_payload(settings, str(values[0])),
                    }
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                    continue
                if custom_id.startswith("h3:queue-pause:") or custom_id.startswith(
                    "h3:queue-resume:"
                ):
                    operation, job_id = custom_id.split(":", 2)[1:]
                    operation = operation.removeprefix("queue-")
                    reply = await _discord_queue_action(settings, operation, job_id, user_id)
                    response_payload = {"type": 4, "data": {"content": reply, "flags": 64}}
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                    continue
                if custom_id.startswith("h3:queue-cancel-confirm:"):
                    job_id = custom_id.split(":", 2)[2]
                    response_payload = {
                        "type": 4,
                        "data": {
                            "content": "Cancel this render job?",
                            "flags": 64,
                            "components": [
                                {
                                    "type": 1,
                                    "components": [
                                        {
                                            "type": 2,
                                            "style": 4,
                                            "label": "Confirm cancel",
                                            "custom_id": f"h3:queue-cancel:{job_id}",
                                        }
                                    ],
                                }
                            ],
                        },
                    }
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                    continue
                if custom_id.startswith("h3:queue-cancel:"):
                    job_id = custom_id.split(":", 2)[2]
                    reply = await _discord_queue_action(settings, "cancel", job_id, user_id)
                    response_payload = {"type": 4, "data": {"content": reply, "flags": 64}}
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                    continue
                if custom_id.startswith("h3:compare:"):
                    clip_id = custom_id.split(":", 2)[2]
                    if not clip_id:
                        continue
                    response_payload = {"type": 5, "data": {"flags": 64}}
                    async with httpx.AsyncClient(timeout=15) as client:
                        callback = await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                        callback.raise_for_status()
                        result = await _discord_post_compare_videos(settings, clip_id)
                        await client.post(
                            f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}/{data['token']}",
                            json={"content": result, "flags": 64},
                        )
                    continue
                if custom_id.startswith("h3:recheck:"):
                    job_id = custom_id.split(":", 2)[2]
                    reply = await _discord_recovery_action(settings, "recheck", job_id, user_id)
                    response_payload = {"type": 4, "data": {"content": reply, "flags": 64}}
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                    continue
                if custom_id.startswith("h3:abort-confirm:"):
                    job_id = custom_id.split(":", 2)[2]
                    response_payload = {
                        "type": 4,
                        "data": {
                            "content": (
                                "Abort this recovery job? This blocks the candidate and clip."
                            ),
                            "flags": 64,
                            "components": [
                                {
                                    "type": 1,
                                    "components": [
                                        {
                                            "type": 2,
                                            "style": 4,
                                            "label": "Confirm abort",
                                            "custom_id": f"h3:abort:{job_id}",
                                        }
                                    ],
                                }
                            ],
                        },
                    }
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                    continue
                if custom_id.startswith("h3:abort:"):
                    job_id = custom_id.split(":", 2)[2]
                    reply = await _discord_recovery_action(settings, "abort", job_id, user_id)
                    response_payload = {"type": 4, "data": {"content": reply, "flags": 64}}
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                    continue
                if custom_id == "h3:runtime-release-confirm":
                    response_payload = {
                        "type": 4,
                        "data": {
                            "content": "Release GPU now? This switches the shared runtime to IDLE.",
                            "flags": 64,
                            "components": [
                                {
                                    "type": 1,
                                    "components": [
                                        {
                                            "type": 2,
                                            "style": 4,
                                            "label": "Confirm GPU release",
                                            "custom_id": "h3:runtime-release",
                                        }
                                    ],
                                }
                            ],
                        },
                    }
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                    continue
                if custom_id == "h3:runtime-release":
                    reply = await _discord_runtime_action(settings, user_id)
                    response_payload = {"type": 4, "data": {"content": reply, "flags": 64}}
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                    continue
                parts = custom_id.split(":", 2)
                if len(parts) != 3:
                    continue
                _, action, token = parts
                try:
                    verified = verify_action_token(settings.notification_action_secret, token)
                except ValueError:
                    continue
                if action != verified.get("action") and action != "reject_menu":
                    continue
                int_received_at = datetime.now()
                if action == "ack":
                    # Immediate defer
                    async with httpx.AsyncClient(timeout=10) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json={"type": 6},
                        )
                    ack_at = datetime.now()
                    ack_latency_ms = (ack_at - int_received_at).total_seconds() * 1000.0
                    logger.info("Discord ACK sent for 'ack'; latency: %.2f ms", ack_latency_ms)

                    reply = await _action(
                        settings, token, "ack", source="DISCORD", actor_id=user_id
                    )
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}/{data['token']}",
                            json={"content": reply, "flags": 64},
                        )
                elif action == "approve":
                    # Immediate defer
                    ack_attempted_at = datetime.now()
                    async with httpx.AsyncClient(timeout=10) as client:
                        ack_response = await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json={"type": 6},
                        )
                    ack_at = datetime.now()
                    ack_latency_ms = (ack_at - int_received_at).total_seconds() * 1000.0
                    logger.info("Discord ACK sent for 'approve'; latency: %.2f ms", ack_latency_ms)

                    phase_a_started_at = datetime.now()
                    reply = await _action(
                        settings,
                        token,
                        "approve",
                        source="DISCORD",
                        actor_id=user_id,
                        interaction_id=str(data["id"]),
                        ack_attempted_at=ack_attempted_at.isoformat(),
                        ack_completed_at=ack_at.isoformat(),
                        ack_http_status=ack_response.status_code,
                        ack_latency_ms=ack_latency_ms,
                    )
                    phase_a_completed_at = datetime.now()
                    phase_a_ms = (phase_a_completed_at - phase_a_started_at).total_seconds() * 1000.0
                    logger.info("Discord Phase A approve completed; duration: %.2f ms", phase_a_ms)

                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}/{data['token']}",
                            json={"content": reply, "flags": 64},
                        )
                elif action == "reroll":
                    ack_attempted_at = datetime.now()
                    async with httpx.AsyncClient(timeout=10) as client:
                        ack_response = await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json={"type": 6},
                        )
                    ack_at = datetime.now()
                    ack_latency_ms = (ack_at - int_received_at).total_seconds() * 1000.0
                    logger.info("Discord ACK sent for 'reroll'; latency: %.2f ms", ack_latency_ms)

                    reply = await _action(
                        settings,
                        token,
                        "reroll",
                        source="DISCORD",
                        actor_id=user_id,
                        interaction_id=str(data["id"]),
                        ack_attempted_at=ack_attempted_at.isoformat(),
                        ack_completed_at=ack_at.isoformat(),
                        ack_http_status=ack_response.status_code,
                        ack_latency_ms=ack_latency_ms,
                    )
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}/{data['token']}",
                            json={"content": reply, "flags": 64},
                        )
                elif action == "rewrite":
                    response_payload = {
                        "type": 9,
                        "data": _rewrite_modal(token),
                    }
                    async with httpx.AsyncClient(timeout=10) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                elif action == "speaker_fix":
                    ack_attempted_at = datetime.now()
                    async with httpx.AsyncClient(timeout=10) as client:
                        ack_response = await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json={"type": 6},
                        )
                    ack_at = datetime.now()
                    ack_latency_ms = (ack_at - int_received_at).total_seconds() * 1000.0
                    logger.info("Discord ACK sent for 'speaker_fix'; latency: %.2f ms", ack_latency_ms)

                    reply = await _action(
                        settings,
                        token,
                        "speaker_fix",
                        source="DISCORD",
                        actor_id=user_id,
                        interaction_id=str(data["id"]),
                        ack_attempted_at=ack_attempted_at.isoformat(),
                        ack_completed_at=ack_at.isoformat(),
                        ack_http_status=ack_response.status_code,
                        ack_latency_ms=ack_latency_ms,
                    )
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}/{data['token']}",
                            json={"content": reply, "flags": 64},
                        )
                elif action in {"retry", "infrastructure_retry"}:
                    ack_attempted_at = datetime.now()
                    async with httpx.AsyncClient(timeout=10) as client:
                        ack_response = await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json={"type": 6},
                        )
                    ack_at = datetime.now()
                    ack_latency_ms = (ack_at - int_received_at).total_seconds() * 1000.0
                    logger.info("Discord ACK sent for 'retry'; latency: %.2f ms", ack_latency_ms)

                    reply = await _action(
                        settings,
                        token,
                        "retry",
                        source="DISCORD",
                        actor_id=user_id,
                        interaction_id=str(data["id"]),
                        ack_attempted_at=ack_attempted_at.isoformat(),
                        ack_completed_at=ack_at.isoformat(),
                        ack_http_status=ack_response.status_code,
                        ack_latency_ms=ack_latency_ms,
                    )
                    async with httpx.AsyncClient(timeout=15) as client:
                        await client.post(
                            f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}/{data['token']}",
                            json={"content": reply, "flags": 64},
                        )
                elif action == "reject_menu" or action == "reject":
                    response_payload = {
                        "type": 4,
                        "data": {
                            "content": "Select the structured rejection reason:",
                            "components": [_reject_select_menu(token)],
                            "flags": 64,
                        },
                    }
                    async with httpx.AsyncClient(timeout=10) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
                else:
                    response_payload = {
                        "type": 4,
                        "data": {
                            "content": "This action must be completed in Studio.",
                            "flags": 64,
                        },
                    }
                    async with httpx.AsyncClient(timeout=10) as client:
                        await client.post(
                            f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                            json=response_payload,
                        )
            elif interaction_type == 5 and custom_id.startswith("h3:approve:"):
                int_received_at = datetime.now()
                token = custom_id.split(":", 2)[2]

                # Immediate defer
                ack_attempted_at = datetime.now()
                async with httpx.AsyncClient(timeout=10) as client:
                    ack_response = await client.post(
                        f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                        json={"type": 5, "data": {"flags": 64}},
                    )
                ack_at = datetime.now()
                ack_latency_ms = (ack_at - int_received_at).total_seconds() * 1000.0
                logger.info("Discord ACK sent for modal 'approve'; latency: %.2f ms", ack_latency_ms)

                reply = await _action(
                    settings,
                    token,
                    "approve",
                    source="DISCORD",
                    actor_id=user_id,
                    interaction_id=str(data["id"]),
                    ack_attempted_at=ack_attempted_at.isoformat(),
                    ack_completed_at=ack_at.isoformat(),
                    ack_http_status=ack_response.status_code,
                    ack_latency_ms=ack_latency_ms,
                )
                async with httpx.AsyncClient(timeout=15) as client:
                    await client.post(
                        f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}/{data['token']}",
                        json={"content": reply, "flags": 64},
                    )
            elif interaction_type == 5 and custom_id.startswith("h3:reject:"):
                int_received_at = datetime.now()
                token = custom_id.split(":", 2)[2]
                reason = _modal_values(data).get("reason", "OTHER").strip()

                # Immediate defer
                ack_attempted_at = datetime.now()
                async with httpx.AsyncClient(timeout=10) as client:
                    ack_response = await client.post(
                        f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                        json={"type": 5, "data": {"flags": 64}},
                    )
                ack_at = datetime.now()
                ack_latency_ms = (ack_at - int_received_at).total_seconds() * 1000.0
                logger.info("Discord ACK sent for modal 'reject'; latency: %.2f ms", ack_latency_ms)

                reply = await _action(
                    settings,
                    token,
                    "reject",
                    source="DISCORD",
                    actor_id=user_id,
                    reason=reason or "OTHER",
                    interaction_id=str(data["id"]),
                    ack_attempted_at=ack_attempted_at.isoformat(),
                    ack_completed_at=ack_at.isoformat(),
                    ack_http_status=ack_response.status_code,
                    ack_latency_ms=ack_latency_ms,
                )
                async with httpx.AsyncClient(timeout=15) as client:
                    await client.post(
                        f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}/{data['token']}",
                        json={"content": reply, "flags": 64},
                    )
            elif interaction_type == 5 and custom_id.startswith("h3:modal_rewrite:"):
                int_received_at = datetime.now()
                token = custom_id.split(":", 2)[2]
                reason = _modal_values(data).get("reason", "").strip()

                ack_attempted_at = datetime.now()
                async with httpx.AsyncClient(timeout=10) as client:
                    ack_response = await client.post(
                        f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback",
                        json={"type": 5, "data": {"flags": 64}},
                    )
                ack_at = datetime.now()
                ack_latency_ms = (ack_at - int_received_at).total_seconds() * 1000.0
                logger.info("Discord ACK sent for modal 'rewrite'; latency: %.2f ms", ack_latency_ms)

                reply = await _action(
                    settings,
                    token,
                    "rewrite",
                    source="DISCORD",
                    actor_id=user_id,
                    reason=reason or "Rewrite requested via Discord",
                    interaction_id=str(data["id"]),
                    ack_attempted_at=ack_attempted_at.isoformat(),
                    ack_completed_at=ack_at.isoformat(),
                    ack_http_status=ack_response.status_code,
                    ack_latency_ms=ack_latency_ms,
                )
                async with httpx.AsyncClient(timeout=15) as client:
                    await client.post(
                        f"https://discord.com/api/v10/webhooks/{settings.discord_application_id}/{data['token']}",
                        json={"content": reply, "flags": 64},
                    )


async def run_discord_bot(settings: AppSettings, stop_event: asyncio.Event) -> None:
    """Keep the Discord gateway alive with bounded reconnect backoff."""
    if not settings.discord_enabled or not settings.discord_bot_token:
        return
    delay = 1.0
    while not stop_event.is_set():
        try:
            await _run_discord_session(settings, stop_event)
        except asyncio.CancelledError:
            raise
        except Exception:
            _discord_runtime.update(
                gateway="RECONNECTING",
                last_error="gateway session failed",
                reconnect_count=int(_discord_runtime.get("reconnect_count", 0)) + 1,
            )
            logger.exception("Discord gateway session failed; reconnecting")
            if stop_event.is_set():
                break
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
            except TimeoutError:
                delay = min(delay * 2, 30.0)
        else:
            delay = 1.0
            if not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=1.0)
                except TimeoutError:
                    continue


def _reject_select_menu(token: str) -> dict[str, Any]:
    from h3_studio.domain.enums import REVIEW_REASON_LABELS

    options = [
        {"label": label, "value": reason.value, "description": f"Reject due to {label.lower()}"}
        for reason, label in REVIEW_REASON_LABELS.items()
    ]
    return {
        "type": 1,
        "components": [
            {
                "type": 3,
                "custom_id": f"h3:select_reject:{token}",
                "placeholder": "Choose rejection reason...",
                "min_values": 1,
                "max_values": min(len(options), 5),
                "options": options[:25],
            }
        ],
    }


def _approve_modal(token: str) -> dict[str, Any]:
    return {
        "custom_id": f"h3:approve:{token}",
        "title": "Approve candidate",
        "components": [
            {
                "type": 1,
                "components": [
                    {
                        "type": 4,
                        "custom_id": "corrections",
                        "label": "Corrections or notes (Optional)",
                        "style": 2,
                        "required": False,
                        "max_length": 1000,
                    }
                ],
            }
        ],
    }


def _reject_modal(token: str) -> dict[str, Any]:
    return {
        "custom_id": f"h3:reject:{token}",
        "title": "Reject candidate",
        "components": [
            {
                "type": 1,
                "components": [
                    {
                        "type": 4,
                        "custom_id": "reason",
                        "label": "Reason",
                        "style": 2,
                        "required": True,
                        "max_length": 1000,
                    }
                ],
            }
        ],
    }


def _rewrite_modal(token: str) -> dict[str, Any]:
    return {
        "custom_id": f"h3:modal_rewrite:{token}",
        "title": "Rewrite Scene & Prompt",
        "components": [
            {
                "type": 1,
                "components": [
                    {
                        "type": 4,
                        "custom_id": "reason",
                        "label": "Revision reason / instructions",
                        "style": 2,
                        "required": True,
                        "max_length": 1000,
                    }
                ],
            }
        ],
    }


def _modal_values(data: dict[str, Any]) -> dict[str, str]:
    values: dict[str, str] = {}
    for row in data.get("data", {}).get("components", []):
        for component in row.get("components", []):
            if "custom_id" in component:
                values[str(component["custom_id"])] = str(component.get("value", ""))
    return values


async def run_notification_bot_loops(settings: AppSettings, stop_event: asyncio.Event) -> None:
    await asyncio.gather(
        run_telegram_bot(settings, stop_event), run_discord_bot(settings, stop_event)
    )


def _discord_interaction_allowed(settings: AppSettings, data: dict[str, Any], user_id: str) -> bool:
    """Fail closed on every Discord scope before processing an interaction."""
    configured_guild = settings.discord_guild_id
    if configured_guild and str(data.get("guild_id", "")) != configured_guild:
        return False
    configured_channel = settings.discord_interaction_channel_id
    if configured_channel and str(data.get("channel_id", "")) != configured_channel:
        return False

    user_allowed = user_id in settings.discord_allowed_user_ids
    member_roles = {str(role_id) for role_id in data.get("member", {}).get("roles", [])}
    role_allowed = bool(member_roles.intersection(settings.discord_allowed_role_ids))
    if settings.discord_allowed_user_ids or settings.discord_allowed_role_ids:
        return user_allowed or role_allowed
    return False
