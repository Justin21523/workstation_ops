"""The production-only LLM adapter for the V3 PromptComposer boundary."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import ValidationError

from h3_studio.integrations.llm.errors import LLMProviderResponseError
from h3_studio.integrations.llm.protocol import LLMGenerationRequest, LLMMessage, LLMProvider
from h3_studio.planning.prompt_composition_v3 import PromptCompositionPacket, PromptDraft

# This is the single server-owned V3 composition policy.  It is intentionally
# not an HTTP request field and its digest is frozen by the V3 result.
COMPOSER_POLICY_TEXT = """Compose only a JSON PromptDraft containing direct model-facing cinematic and performative prose from the supplied packet.
Never mention application, planning, approval, authorization, production, workflow, candidate, database, provenance, test, clip-index, segment, seed, artifact, hash, path, or other backend-control-plane concepts. Rewrite any such input wording as observable on-screen physical state.
Do not invent, omit, reorder, or alter authoritative beat IDs or placeholders.
All character placeholders in summary_text and beat_segments must use double-bracket syntax like [[CHARACTER_1]], never bare identifiers.
For dialogue beats (e.g. dialogue_1), the beat_segment text must be EXACTLY the dialogue placeholder token (e.g. [[DIALOGUE_EVENT_1]]), with no surrounding speech verbs, narration, or punctuation.
In summary_text, write a concise scene summary mentioning only [[CHARACTER_...]] placeholders. NEVER write [[DIALOGUE_EVENT_...]] tokens in summary_text; summarize speech only as speaking the line (e.g. 'speaks the line and settles into silence'). NEVER include phrases suggesting continuing, trailing, or unfinished speech (e.g. do not say 'finishes the thought', 'continues speaking', 'explains further', or 'adds'); characters speak only their authorized line and remain silent afterwards.
In camera_text, describe the camera framing, angle, and movement reflecting the packet's camera_intent or shot_intent. If camera is static or unstated, provide a concise framing description.
In performance_text, reflect the emotion, acting tone, and psychological progression from emotion_intent.
Do not invent custom placeholders or beat IDs (e.g. do not invent OPENING_STATE_PLACEHOLDER).
Every beat_id from the packet must appear in beat_segments in exact authoritative order: every dialogue, closure, and reaction beat (e.g. reaction_1) must each have its own segment.
If repair_errors are present, you MUST fix all listed errors. If PLACEHOLDER_OUT_OF_SCOPE is reported for summary_text, you MUST remove all [[DIALOGUE_EVENT_...]] tokens from summary_text. If ALL_REQUIRED_TEMPORAL_BEATS_REFERENCED is reported, you MUST ensure every single beat_id has its own beat_segment in exact order. If MISSING_CAMERA_PROSE is reported, you MUST provide camera_text. If MISSING_PERFORMANCE_PROSE is reported, you MUST provide performance_text.
Return JSON matching the supplied schema and no markdown."""
COMPOSER_POLICY_SHA256 = hashlib.sha256(COMPOSER_POLICY_TEXT.encode("utf-8")).hexdigest()


def _format_generic_repair_feedback(
    repair_errors: tuple[str, ...], packet: PromptCompositionPacket | None = None
) -> list[str]:
    """Provide generic, production-safe schema and placeholder guidance for repair errors."""
    formatted: list[str] = []
    authoritative_beats = list(packet.authoritative_beat_id_sequence()) if packet else []
    for err in repair_errors:
        code = err.split(":")[0] if ":" in err else err
        if code == "NO_PLAIN_INTERNAL_CHARACTER_IDENTIFIER":
            formatted.append(
                f"{err} -> Syntax rule: all character identifiers in summary_text and beat_segments must use double brackets like [[CHARACTER_1]], never bare words like CHARACTER_1."
            )
        elif code == "MISSING_DIALOGUE_PLACEHOLDER":
            formatted.append(
                f"{err} -> Syntax rule: beat_segments for dialogue beats must include the exact dialogue placeholder token like [[DIALOGUE_EVENT_1]]."
            )
        elif code == "DIALOGUE_BEAT_PLACEHOLDER_ONLY":
            formatted.append(
                f"{err} -> Syntax rule: beat_ids contains the beat identifier (e.g. dialogue_1), and text must be EXACTLY the bracketed dialogue placeholder (e.g. [[DIALOGUE_EVENT_1]]) with no surrounding words."
            )
        elif code == "ALL_REQUIRED_TEMPORAL_BEATS_REFERENCED":
            formatted.append(
                f"{err} -> Coverage rule: every beat_id from the packet must appear in beat_segments: {authoritative_beats}."
            )
        elif code == "PLACEHOLDER_OUT_OF_SCOPE":
            formatted.append(
                f"{err} -> Scope rule: [[DIALOGUE_EVENT_...]] tokens are FORBIDDEN in summary_text. ONLY [[CHARACTER_...]] tokens are allowed in summary_text. Completely remove all [[DIALOGUE_EVENT_...]] tokens from summary_text."
            )
        elif code == "TEMPORAL_BEAT_SEQUENCE_MATCH":
            formatted.append(
                f"{err} -> Sequence rule: beat_segments must appear in the exact authoritative beat order: {authoritative_beats}."
            )
        elif code == "MISSING_CAMERA_PROSE":
            formatted.append(
                f"{err} -> Camera rule: camera_text must be provided to describe camera framing, movement, or angle reflecting camera_intent."
            )
        elif code == "MISSING_PERFORMANCE_PROSE":
            formatted.append(
                f"{err} -> Performance rule: performance_text must be provided describing the emotional tone and acting nuances from emotion_intent."
            )
        elif code == "UNAUTHORIZED_CONTINUED_SPEECH_IMPLICATION":
            formatted.append(
                f"{err} -> Speech boundary rule: do not imply continuing speech or finishing thoughts in {err.split(':')[-1]}. Characters speak only their authorized line and remain silent with closed lips."
            )
        elif code == "NO_BACKEND_CONTROL_PLANE_PROSE":
            formatted.append(
                f"{err} -> Rewrite this as direct visual/cinematic instructions for the generated shot. Remove application, planning, clip-index, approval, authorization, workflow, candidate, database, provenance, test, seed, artifact, hash, and path terminology. Keep only observable physical state."
            )
        else:
            formatted.append(err)
    return formatted


class LLMProviderPromptComposer:
    """Translate typed packet data to/from the existing async LLMProvider."""

    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider

    async def compose(
        self, packet: PromptCompositionPacket, *, repair_errors: tuple[str, ...] = ()
    ) -> PromptDraft:
        feedback = _format_generic_repair_feedback(repair_errors, packet) if repair_errors else []
        request_payload: dict[str, Any] = {}
        if feedback:
            request_payload["REPAIR_INSTRUCTIONS"] = (
                "The previous draft was rejected for the following errors. You MUST fix them in the returned JSON:"
            )
            request_payload["repair_errors"] = feedback
        request_payload["packet"] = packet.model_dump(mode="json")
        response = await self._provider.generate(
            LLMGenerationRequest(
                messages=(
                    LLMMessage(role="system", content=COMPOSER_POLICY_TEXT),
                    LLMMessage(
                        role="user",
                        content=json.dumps(request_payload, ensure_ascii=False, sort_keys=True),
                    ),
                ),
                temperature=0.2,
                top_p=0.8,
                max_tokens=4096,
                json_schema=PromptDraft.model_json_schema(),
                structured_output_mode="json_schema",
                cache_prompt=not repair_errors,
            )
        )
        try:
            payload = json.loads(response.content)
            return PromptDraft.model_validate(payload)
        except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as exc:
            raise LLMProviderResponseError("PROMPT_COMPOSER_INVALID_DRAFT") from exc
