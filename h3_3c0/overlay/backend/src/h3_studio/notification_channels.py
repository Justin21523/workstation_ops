from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

from h3_studio.core.config import AppSettings
from h3_studio.db.models import NotificationEvent


logger = logging.getLogger(__name__)

# H3-0: renders started by regression / experiment scripts must not post to the public channel.
# A render is a test run when H3_TEST_RUN=1 is set for this process, when the event target carries test_run=true,
# or while the flag file below exists and has not expired (the scripts write it before rendering and remove it after).
TEST_RUN_FLAG = Path(os.environ.get("H3_TEST_RUN_FLAG", "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/test_run.flag"))
_ENDING_PLACEHOLDERS = {"", "x", "xx", "tbd", "todo", "none", "null", "n/a", "na", "placeholder", "—", "-"}


class DiscordDeliveryError(RuntimeError):
    """Actionable Discord REST failure retained by the notification outbox."""


async def send_mobile(event: NotificationEvent, settings: AppSettings) -> None:
    """Send a concise push notification through ntfy when explicitly enabled."""
    if not settings.mobile_notifications_enabled or not settings.mobile_ntfy_topic:
        return
    headers = {"Title": event.title, "Priority": "high" if event.severity == "ERROR" else "default"}
    if settings.mobile_ntfy_token:
        headers["Authorization"] = f"Bearer {settings.mobile_ntfy_token}"
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(
            f"{settings.mobile_ntfy_url.rstrip('/')}/{settings.mobile_ntfy_topic}",
            content=event.body.encode(),
            headers=headers,
        )
        response.raise_for_status()


def action_token(secret: str, *, notification_id: str, action: str, target: dict[str, Any]) -> str:
    payload: dict[str, Any] = {
        "notification_id": notification_id,
        "action": action,
        "target": target,
        "exp": int(time.time()) + 86400,
    }
    encoded = (
        base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )
    signature = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    return f"{encoded}.{signature}"


def compact_action_token(secret: str, *, notification_id: str, action: str) -> str:
    """Create a Telegram-safe token (Telegram limits callback_data to 64 bytes)."""
    expires = str(int(time.time()) + 86400)
    unsigned = f"{notification_id.replace('-', '')}:{action}:{expires}"
    signature = hmac.new(secret.encode(), unsigned.encode(), hashlib.sha256).hexdigest()[:16]
    return f"{unsigned}:{signature}"


def verify_action_token(secret: str, token: str) -> dict[str, Any]:
    if "." not in token:
        try:
            notification_id, action, expires, signature = token.split(":")
            unsigned = f"{notification_id}:{action}:{expires}"
            expected = hmac.new(secret.encode(), unsigned.encode(), hashlib.sha256).hexdigest()[:16]
            if not hmac.compare_digest(signature, expected):
                raise ValueError("invalid action signature")
            if int(expires) < int(time.time()):
                raise ValueError("action token expired")
            return {"notification_id": notification_id, "action": action, "exp": int(expires)}
        except (ValueError, TypeError) as exc:
            raise ValueError("invalid action token") from exc
    try:
        encoded, signature = token.rsplit(".", 1)
        expected = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError("invalid action signature")
        padding = "=" * (-len(encoded) % 4)
        payload = json.loads(base64.urlsafe_b64decode((encoded + padding).encode()))
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid action token") from exc
    if not isinstance(payload, dict) or int(payload.get("exp", 0)) < int(time.time()):
        raise ValueError("action token expired")
    return payload


def _actions(event: NotificationEvent, secret: str) -> list[dict[str, Any]]:
    return [
        {
            "text": action.title(),
            "action": action,
            "callback_data": compact_action_token(
                secret, notification_id=str(event.id), action=action
            ),
        }
        for action in ("approve", "reject", "reroll", "ack")
    ]


def is_test_run(event: NotificationEvent) -> bool:
    """True when this notification belongs to a test render or test episode (see TEST_RUN_FLAG)."""
    if os.environ.get("H3_TEST_RUN", "").strip().lower() in {"1", "true", "yes"}:
        return True
    target = event.target_json or {}
    if target.get("test_run") is True:
        return True
    try:
        flag = json.loads(TEST_RUN_FLAG.read_text())
    except (OSError, ValueError):
        return False
    if not isinstance(flag, dict) or float(flag.get("until_epoch", 0) or 0) < time.time():
        return False
    clip_ids = {str(item).replace("-", "") for item in (flag.get("clip_ids") or [])}
    episode_ids = {str(item).replace("-", "") for item in (flag.get("episode_ids") or [])}
    if not clip_ids and not episode_ids:
        return True
    clip_id = str(getattr(event, "clip_id", "") or target.get("clip_id") or "").replace("-", "")
    episode_id = str(getattr(event, "episode_id", "") or target.get("episode_id") or "").replace("-", "")
    return (bool(clip_id) and clip_id in clip_ids) or (bool(episode_id) and episode_id in episode_ids)


def _ending_text(state: object) -> str:
    """Expected/actual ending text; empty or placeholder values show as 'not set' instead of 'x' or None."""
    if not isinstance(state, dict):
        return "—（未設定）"
    text = str(state.get("description") or state.get("summary") or "").strip()
    if text.lower() in _ENDING_PLACEHOLDERS or len(text) < 3:
        return "—（未設定）"
    return text


def _probe_media(data: bytes) -> dict[str, Any]:
    """Read the real width/height/fps/duration/codecs with ffprobe (the review card has none of them)."""
    with tempfile.TemporaryDirectory(prefix="h3-discord-probe-") as directory:
        path = Path(directory) / "clip.mp4"
        path.write_bytes(data)
        try:
            done = subprocess.run(
                ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                capture_output=True, text=True, timeout=30, check=False,
            )
            info = json.loads(done.stdout or "{}")
        except (OSError, subprocess.SubprocessError, ValueError):
            return {}
    streams = info.get("streams", []) if isinstance(info, dict) else []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    fps = None
    try:
        num, _, den = str(video.get("avg_frame_rate", "")).partition("/")
        fps = round(float(num) / float(den or 1), 2) if float(den or 1) else None
    except (ValueError, ZeroDivisionError):
        fps = None
    duration = (info.get("format", {}) or {}).get("duration") or video.get("duration")
    result = {
        "width": video.get("width"), "height": video.get("height"), "fps": fps,
        "duration_sec": round(float(duration), 2) if duration else None,
        "video_codec": video.get("codec_name"), "audio_codec": audio.get("codec_name"),
        "sample_rate": int(audio["sample_rate"]) if str(audio.get("sample_rate", "")).isdigit() else None,
        "audio_channels": audio.get("channels"),
    }
    return {key: value for key, value in result.items() if value not in (None, "")}


def _media_summary(media_info: dict[str, Any], probed: dict[str, Any]) -> str:
    """Media field: ffprobe values first, then what the render recorded; missing parts are left out (never 'None' or '?')."""
    output = media_info.get("output_metadata", {}) if isinstance(media_info, dict) else {}
    artifact = (output.get("video_artifact") or {}) if isinstance(output, dict) else {}
    recorded = ((artifact.get("metadata") or {}).get("metadata") or {}) if isinstance(artifact, dict) else {}

    def pick(key: str) -> Any:
        for source in (probed, recorded, output if isinstance(output, dict) else {}):
            if source.get(key) not in (None, ""):
                return source[key]
        return None

    parts = []
    if pick("width") and pick("height"):
        parts.append(f"{pick('width')}x{pick('height')}")
    if pick("fps"):
        parts.append(f"{pick('fps')} fps")
    duration = pick("duration_sec") or pick("duration") or media_info.get("duration_sec")
    if duration:
        parts.append(f"{round(float(duration), 2)} s")
    codecs = "/".join(str(c) for c in (pick("video_codec"), pick("audio_codec")) if c)
    if codecs:
        parts.append(codecs)
    if pick("sample_rate"):
        parts.append(f"{pick('sample_rate')} Hz")
    return " · ".join(parts) or "—（讀不到影片資訊）"


# Actions the Discord bot can execute (notification_bots._action); anything else is never offered as a button.
_ACTION_BUTTONS = (
    ("reroll", "Reroll", 2),
    ("rewrite", "Rewrite", 2),
    ("speaker_fix", "Speaker Fix", 2),
    ("infrastructure_retry", "Retry Render", 1),
)


def _eligible_action_buttons(event: NotificationEvent, secret: str, eligibility: dict[str, Any]) -> list[dict[str, Any]]:
    """One enabled button per action the Eligible Actions list allows; ineligible actions are not shown at all."""
    buttons = []
    for key, label, style in _ACTION_BUTTONS:
        if not (isinstance(eligibility.get(key), dict) and eligibility[key].get("eligible")):
            continue
        action = "retry" if key == "infrastructure_retry" else key
        token = compact_action_token(secret, notification_id=str(event.id), action=action)
        buttons.append({"type": 2, "style": style, "label": label, "custom_id": f"h3:{action}:{token}"})
    return buttons


def _discord_components(
    event: NotificationEvent,
    secret: str,
    card: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    has_candidate = bool((event.target_json or {}).get("candidate_id"))
    ack_token = compact_action_token(secret, notification_id=str(event.id), action="ack")
    if not has_candidate:
        return [
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 2,
                        "label": "Acknowledge",
                        "custom_id": f"h3:ack:{ack_token}",
                    }
                ],
            }
        ]

    candidate_data = card.get("candidate", {}) if card else {}
    candidate_status = str(candidate_data.get("status") or "")
    is_canonical = bool(card.get("canonical")) if card else False
    clip_data = card.get("clip", {}) if card else {}
    has_canonical = bool(clip_data.get("canonical_candidate_id")) if card else False

    # Resolved states
    if is_canonical or candidate_status == "APPROVED":
        return [
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 3,
                        "label": "✓ Approved",
                        "custom_id": "h3:noop_approved",
                        "disabled": True,
                    },
                    {
                        "type": 2,
                        "style": 2,
                        "label": "Acknowledge",
                        "custom_id": f"h3:ack:{ack_token}",
                    },
                ],
            }
        ]

    if has_canonical and not is_canonical:
        return [
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 2,
                        "label": "⟳ Superseded",
                        "custom_id": "h3:noop_superseded",
                        "disabled": True,
                    },
                    {
                        "type": 2,
                        "style": 2,
                        "label": "Acknowledge",
                        "custom_id": f"h3:ack:{ack_token}",
                    },
                ],
            }
        ]

    if candidate_status == "REJECTED":
        rejected = {"type": 2, "style": 4, "label": "✗ Rejected", "custom_id": "h3:noop_rejected", "disabled": True}
        ack = {"type": 2, "style": 2, "label": "Acknowledge", "custom_id": f"h3:ack:{ack_token}"}
        extra = _eligible_action_buttons(event, secret, card.get("eligibility", {}) if card else {})
        row = [rejected, *extra, ack]
        return [{"type": 1, "components": row[:5]}] + ([{"type": 1, "components": row[5:]}] if len(row) > 5 else [])

    if candidate_status == "FAILED":
        eligibility = card.get("eligibility", {}) if card else {}
        row = [*_eligible_action_buttons(event, secret, eligibility),
               {"type": 2, "style": 2, "label": "Acknowledge", "custom_id": f"h3:ack:{ack_token}"}]
        return [{"type": 1, "components": row[:5]}]

    # Active review state
    eligibility = card.get("eligibility", {}) if card else {}
    can_approve = (
        eligibility.get("approve", {}).get("eligible", True) if "approve" in eligibility else True
    )
    can_reroll = (
        eligibility.get("reroll", {}).get("eligible", True) if "reroll" in eligibility else True
    )
    can_rewrite = (
        eligibility.get("rewrite", {}).get("eligible", True) if "rewrite" in eligibility else True
    )
    can_speaker_fix = (
        eligibility.get("speaker_fix", {}).get("eligible", False)
        if "speaker_fix" in eligibility
        else False
    )

    approve_token = compact_action_token(secret, notification_id=str(event.id), action="approve")
    reroll_token = compact_action_token(secret, notification_id=str(event.id), action="reroll")
    rewrite_token = compact_action_token(secret, notification_id=str(event.id), action="rewrite")
    speaker_token = compact_action_token(secret, notification_id=str(event.id), action="speaker_fix")
    reject_token = compact_action_token(secret, notification_id=str(event.id), action="reject")

    clip_index = int(clip_data.get("clip_index") or 1)
    # H3-0: with an Eligible Actions answer, show only the buttons that are eligible (and that the bot can execute);
    # without one (the eligibility call failed) keep the old behaviour.
    has_eligibility = bool(eligibility)
    row1 = []
    if can_approve or not has_eligibility:
        row1.append({"type": 2, "style": 3, "label": "Approve & Continue",
                     "custom_id": f"h3:approve:{approve_token}", "disabled": not can_approve})
    if can_reroll or not has_eligibility:
        row1.append({"type": 2, "style": 2, "label": "Reroll",
                     "custom_id": f"h3:reroll:{reroll_token}", "disabled": not can_reroll})
    if can_rewrite or not has_eligibility:
        row1.append({"type": 2, "style": 2, "label": "Rewrite",
                     "custom_id": f"h3:rewrite:{rewrite_token}", "disabled": not can_rewrite})
    if clip_index > 1 and (can_speaker_fix or not has_eligibility):
        row1.append({"type": 2, "style": 2, "label": "Speaker Fix",
                     "custom_id": f"h3:speaker_fix:{speaker_token}", "disabled": not can_speaker_fix})
    row1.append(
        {
            "type": 2,
            "style": 4,
            "label": "Reject",
            "custom_id": f"h3:reject_menu:{reject_token}",
        }
    )

    rows = [{"type": 1, "components": row1}]
    if len(row1) >= 5:
        rows.append(
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 2,
                        "label": "Acknowledge",
                        "custom_id": f"h3:ack:{ack_token}",
                    }
                ],
            }
        )
    else:
        row1.append(
            {
                "type": 2,
                "style": 2,
                "label": "Acknowledge",
                "custom_id": f"h3:ack:{ack_token}",
            }
        )
    return rows


async def _load_discord_media(
    event: NotificationEvent, settings: AppSettings
) -> tuple[dict[str, Any], bytes | None, str | None]:
    target = event.target_json or {}
    candidate_id = target.get("candidate_id")
    if not candidate_id:
        return {}, None, None
    origin = f"http://{settings.api_host}:{settings.api_port}"
    async with httpx.AsyncClient(timeout=60) as client:
        card_response = await client.get(
            f"{origin}/api/v1/review/candidates/{candidate_id}/review-card"
        )
        card_response.raise_for_status()
        card = card_response.json()
        try:
            elig_response = await client.get(
                f"{origin}/api/v1/review/candidates/{candidate_id}/eligibility"
            )
            if elig_response.is_success:
                card["eligibility"] = elig_response.json()
        except Exception:
            pass
        try:
            draft_response = await client.get(
                f"{origin}/api/v1/review/actions/{candidate_id}/approval-draft"
            )
            if draft_response.is_success:
                card["approval_draft"] = draft_response.json()
        except Exception:
            pass
        try:
            detail_response = await client.get(f"{origin}/api/v1/review/candidates/{candidate_id}/detail")
            if detail_response.is_success:
                advanced = detail_response.json().get("advanced_qc")
                if isinstance(advanced, dict):
                    card["advanced_qc_summary"] = {
                        "status": advanced.get("status"), "quality_status": advanced.get("quality_status")}
        except Exception:
            pass
        media_url = card.get("media", {}).get("rendered_video_url")
        if not media_url:
            return card, None, None
        media_response = await client.get(f"{origin}{media_url}")
        media_response.raise_for_status()
        media = media_response.content
        if isinstance(card.get("media"), dict):
            card["media"]["probed"] = _probe_media(media)
    filename = f"clip_{card.get('clip', {}).get('clip_index', 'unknown')}_candidate.mp4"
    if len(media) <= settings.discord_max_upload_bytes:
        return card, media, filename
    with tempfile.TemporaryDirectory(prefix="h3-discord-preview-") as directory:
        source = Path(directory) / "source.mp4"
        preview = Path(directory) / "preview.mp4"
        source.write_bytes(media)
        result = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-vf",
                "scale=min(736,iw):-2",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "30",
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-movflags",
                "+faststart",
                str(preview),
            ],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if result.returncode != 0 or not preview.is_file():
            raise DiscordDeliveryError("unable to create compressed Discord preview")
        compressed = preview.read_bytes()
    if len(compressed) > settings.discord_max_upload_bytes:
        raise DiscordDeliveryError(
            f"compressed Discord preview exceeds {settings.discord_max_upload_bytes} bytes"
        )
    return card, compressed, filename


async def send_telegram(event: NotificationEvent, settings: AppSettings) -> None:
    if not settings.telegram_enabled or not settings.telegram_bot_token:
        return
    keyboard = [[item] for item in _actions(event, settings.notification_action_secret)]
    async with httpx.AsyncClient(timeout=15) as client:
        for chat_id in settings.telegram_allowed_chat_ids:
            response = await client.post(
                f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": f"{event.title}\n\n{event.body}",
                    "reply_markup": {"inline_keyboard": keyboard},
                },
            )
            response.raise_for_status()


async def build_discord_message(
    event: NotificationEvent, settings: AppSettings
) -> tuple[dict[str, Any], bytes | None, str | None]:
    """Build the Discord payload (embed + buttons) without sending it; used by send_discord and by dry-run previews."""
    card, media, filename = await _load_discord_media(event, settings)
    embed = {
        "title": event.title,
        "description": event.body,
        "color": 0x7587FF,
        "footer": {"text": f"H3 Studio event {event.event_key}"},
    }
    if card:
        episode = card.get("episode", {})
        clip = card.get("clip", {})
        candidate = card.get("candidate", {})
        latent = card.get("latent", {})
        media_info = card.get("media", {})
        qc = card.get("qc", {})
        output = media_info.get("output_metadata", {}) if isinstance(media_info, dict) else {}
        prompt = str(candidate.get("prompt") or "")
        references = candidate.get("reference_snapshot", [])
        ref_parts = []
        for item in references:
            if isinstance(item, dict):
                kind = item.get("slot_kind") or "PICTURE"
                idx = item.get("slot_index") or "?"
                label = item.get("character_label") or item.get("checksum") or "?"
                ref_parts.append(f"{kind} {idx} → {label}")
        reference_text = ", ".join(ref_parts) or "—"
        qc_failures = qc.get("critical_failures", qc.get("failures", []))
        qc_warnings = qc.get("warnings", [])
        embed["title"] = (
            f"Episode {episode.get('episode_number', '?')} · "
            f"Clip {clip.get('clip_index', '?')} · "
            f"Candidate {candidate.get('candidate_number', '?')}"
        )
        fields: list[dict[str, object]] = [
            {
                "name": "Status",
                "value": str(candidate.get("status", "UNKNOWN")),
                "inline": True,
            },
            {
                "name": "Canonical",
                "value": "YES" if card.get("canonical") else "NO",
                "inline": True,
            },
            {
                "name": "Speaker",
                "value": (
                    f"{clip.get('expected_first_speaker') or '?'} → "
                    f"{clip.get('expected_last_speaker') or '?'}"
                ),
                "inline": True,
            },
            {
                "name": "PromptMaster",
                "value": str(candidate.get("prompt_master_version") or "—"),
                "inline": True,
            },
            {
                "name": "Speaker mapping",
                "value": ", ".join(
                    str(item.get("character_label") or item.get("speaker_key") or "?")
                    for item in card.get("speaker_mapping", [])
                    if isinstance(item, dict)
                )
                or "—",
                "inline": True,
            },
            {
                "name": "Observed speaker",
                "value": (
                    f"{clip.get('actual_first_speaker')} → {clip.get('actual_last_speaker')}"
                    if clip.get("actual_first_speaker") and clip.get("actual_last_speaker")
                    else "Not evaluated"
                ),
                "inline": True,
            },
            {"name": "Seed", "value": str(candidate.get("seed") or "—"), "inline": True},
            {
                "name": "Prompt hash",
                "value": hashlib.sha256(prompt.encode()).hexdigest()[:16] if prompt else "—",
                "inline": True,
            },
            {
                "name": "Workflow",
                "value": (
                    f"{latent.get('workflow_mode', 'START')} · "
                    f"{latent.get('workflow_profile_key') or 'h3_start_voicelock'}"
                ),
                "inline": True,
            },
            {
                "name": "Latent chain",
                "value": (
                    f"{latent.get('workflow_mode', '?')} · "
                    f"prev={latent.get('previous_clip_index', '—')} · "
                    f"video={latent.get('video_context', '—')} · "
                    f"audio={latent.get('audio_context', '—')}"
                )[:1024],
                "inline": False,
            },
            {"name": "References", "value": reference_text[:1024], "inline": False},
            {
                "name": "Media",
                "value": _media_summary(media_info, media_info.get("probed", {}) if isinstance(media_info, dict) else {}),
                "inline": False,
            },
            {
                "name": "QC",
                "value": (
                    "critical failures: "
                    f"{len(qc_failures) if isinstance(qc_failures, list) else 0} · "
                    f"{'warnings: ' + str(len(qc_warnings)) if isinstance(qc_warnings, list) else '0'}"
                    + (
                        f" · auto QC: {card['advanced_qc_summary'].get('status')}"
                        f" ({card['advanced_qc_summary'].get('quality_status')})"
                        if isinstance(card.get("advanced_qc_summary"), dict)
                        and card["advanced_qc_summary"].get("status")
                        else ""
                    )
                ),
                "inline": False,
            },
        ]
        expected_ending = clip.get("expected_ending_state") or {}
        expected_ending_desc = _ending_text(expected_ending)
        actual_ending = clip.get("actual_ending_state") or {}
        actual_ending_desc = actual_ending.get("description") or actual_ending.get("summary")
        actual_ending_status = "CONFIRMED" if actual_ending_desc else "DRAFT (unconfirmed)"

        draft_proposals = (
            card.get("approval_draft", {}).get("proposed_memory_deltas", [])
            if isinstance(card.get("approval_draft"), dict)
            else []
        )

        eligible_labels = []
        eligibility = card.get("eligibility", {}) if isinstance(card.get("eligibility"), dict) else {}
        for k, lbl in [
            ("approve", "Approve"),
            ("reroll", "Reroll"),
            ("rewrite", "Rewrite"),
            ("speaker_fix", "Speaker Fix"),
            ("infrastructure_retry", "Infra Retry"),
        ]:
            if eligibility.get(k, {}).get("eligible"):
                eligible_labels.append(lbl)

        fields.extend(
            [
                {
                    "name": "Expected Ending (Target)",
                    "value": str(expected_ending_desc)[:1024],
                    "inline": False,
                },
                {
                    "name": "Actual Ending (Rendered Truth)",
                    "value": f"Status: {actual_ending_status}\n{actual_ending_desc or 'Awaiting operator confirmation'}"[
                        :1024
                    ],
                    "inline": False,
                },
                {
                    "name": "Memory Proposals",
                    "value": (
                        f"{len(draft_proposals)} pending proposal(s)"
                        if draft_proposals
                        else "None (0 deltas)"
                    ),
                    "inline": True,
                },
                {
                    "name": "Eligible Actions",
                    "value": ", ".join(eligible_labels) if eligible_labels else "None",
                    "inline": True,
                },
            ]
        )
        embed["fields"] = fields
    payload: dict[str, Any] = {
        "embeds": [embed],
        "components": _discord_components(event, settings.notification_action_secret, card=card),
    }
    if media is None:
        payload["content"] = "Video preview unavailable; open Tauri for local media."
    return payload, media, filename


async def send_discord(
    event: NotificationEvent,
    settings: AppSettings,
    *,
    existing_message_id: str | None = None,
) -> dict[str, Any] | None:
    if (
        not settings.discord_enabled
        or not settings.discord_bot_token
        or not settings.discord_channel_id
    ):
        return None
    if is_test_run(event):
        logger.info("test run: Discord notification %s not sent to the public channel", event.event_key)
        return None
    payload, media, filename = await build_discord_message(event, settings)
    async with httpx.AsyncClient(timeout=15) as client:
        url = f"https://discord.com/api/v10/channels/{settings.discord_channel_id}/messages"
        headers = {"Authorization": f"Bot {settings.discord_bot_token}"}
        if existing_message_id:
            response = await client.patch(
                f"{url}/{existing_message_id}", headers=headers, json=payload
            )
            if response.is_error:
                raise DiscordDeliveryError(
                    f"PATCH lifecycle message failed: HTTP {response.status_code}"
                )
        if media is None:
            if not existing_message_id:
                response = await client.post(url, headers=headers, json=payload)
        else:
            if not existing_message_id:
                response = await client.post(
                    url,
                    headers=headers,
                    data={"payload_json": json.dumps(payload)},
                    files={"files[0]": (filename or "preview.mp4", media, "video/mp4")},
                )
        if response.is_error:
            try:
                error = response.json()
                detail = (
                    f"{error.get('message', 'request failed')} code={error.get('code', 'unknown')}"
                )
            except (ValueError, TypeError):
                detail = response.text[:180]
            raise DiscordDeliveryError(f"HTTP {response.status_code}: {detail}")
        try:
            result = response.json()
        except (ValueError, TypeError):
            return None
        return result if isinstance(result, dict) else None
