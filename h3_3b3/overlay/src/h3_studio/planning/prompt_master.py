from __future__ import annotations

import hashlib
from collections.abc import Mapping

from pydantic import BaseModel

from h3_studio.planning.prompt_validator import validate_complete_prompt
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import (
    SpeakerPromptPlan,
    build_speaker_locked_prompt_blocks,
)


class PromptMasterBlock(BaseModel):
    key: str
    title: str
    content: str


class PromptMasterResult(BaseModel):
    blocks: list[PromptMasterBlock]
    final_prompt: str
    prompt_sha256: str
    dialogue_sha256: str


class PromptMaster:
    """Deterministic H3 prompt formatter; LLM text is treated only as validated data."""

    version = "pm-v2"

    @staticmethod
    def dialogue_bytes(spec: ClipSpec) -> bytes:
        return "\n".join(
            turn.text for turn in sorted(spec.dialogue_turns, key=lambda item: item.order)
        ).encode("utf-8")

    @classmethod
    def validate_dialogue_parity(cls, spec: ClipSpec, prompt: str) -> str:
        """Fail closed if PromptMaster loses any validated exact dialogue."""
        for turn in sorted(spec.dialogue_turns, key=lambda item: item.order):
            if turn.text not in prompt:
                raise ValueError("PROMPT_DIALOGUE_PARITY_FAILED")
        return hashlib.sha256(cls.dialogue_bytes(spec)).hexdigest()

    def format_to_result(
        self,
        spec: ClipSpec,
        *,
        speaker_audio_tags: Mapping[str, str] | None = None,
        environment_authority: Mapping[str, object] | None = None,
        current_temporal_authority: Mapping[str, object] | None = None,
        picture_authority_required: bool = False,
        workflow_role: str | None = None,
    ) -> PromptMasterResult:
        plan = SpeakerPromptPlan(
            bindings=spec.bindings,
            present_subject_keys=spec.present_subject_keys,
            dialogue_turns=spec.dialogue_turns,
            style=spec.style,
            continuity=spec.continuity,
            story_intent=(f"PURPOSE:\n{spec.purpose}\n\n{spec.story_intent}"),
            camera=spec.camera,
            actions=spec.actions,
            audio=spec.audio,
            ending_state=spec.ending_state,
            auxiliary_audio_slots=spec.auxiliary_audio_slots,
            allowed_video_audio_slots=spec.allowed_video_audio_slots,
            picture_authority_required=picture_authority_required,
        )
        blocks_data = build_speaker_locked_prompt_blocks(
            plan,
            speaker_audio_tags=speaker_audio_tags,
        )
        if workflow_role == "START":
            continuity = next((item for item in blocks_data if item["key"] == "continuity"), None)
            if continuity is not None:
                continuity["content"] = continuity["content"].replace(
                    "BEGIN FROM THE EXACT APPROVED ENDING STATE OF THE PREVIOUS CLIP.\n",
                    "BEGIN FROM THE AUTHORITATIVE START STATE OF THIS EPISODE.\n",
                )
        continuity = next((item for item in blocks_data if item["key"] == "continuity"), None)
        if continuity is not None:
            planned_ending = spec.planned_ending_state
            planned_environment = (
                planned_ending.environment_state if planned_ending is not None else {}
            )
            temporal = dict(current_temporal_authority or planned_environment)
            current_facts = "; ".join(
                f"{key}={value}" for key, value in temporal.items() if value
            )
            approved_facts = "; ".join(
                f"{key}={value}" for key, value in (environment_authority or {}).items() if value
            )
            continuity["content"] += (
                "\n\nTEMPORAL / ENVIRONMENT CONTINUITY LOCK:\n"
                "This Clip is one continuous real-time moment. "
                "Maintain the authorized current time of day, lighting phase, location, weather, "
                "exposure, and color temperature from opening through the final frame. "
                "Keep the sun angle, sky phase, background illumination, and color temperature stable. "
                "The final frame remains in the same authorized lighting phase as the opening frame. "
                f"Current authorized state: {current_facts or 'not specified'}. "
                f"Previous approved facts: {approved_facts or 'none recorded'}."
            )
        formatted = []
        blocks = []
        for b in blocks_data:
            formatted.append(f"{b['title']}:\n\n{b['content']}")
            blocks.append(PromptMasterBlock(key=b["key"], title=b["title"], content=b["content"]))

        final_prompt = "\n\n\n".join(formatted).strip()
        validated_prompt = validate_complete_prompt(final_prompt)
        prompt_sha256 = hashlib.sha256(validated_prompt.encode("utf-8")).hexdigest()
        dialogue_sha256 = hashlib.sha256(self.dialogue_bytes(spec)).hexdigest()

        return PromptMasterResult(
            blocks=blocks,
            final_prompt=validated_prompt,
            prompt_sha256=prompt_sha256,
            dialogue_sha256=dialogue_sha256,
        )

    def format(
        self,
        spec: ClipSpec,
        *,
        speaker_audio_tags: Mapping[str, str] | None = None,
        environment_authority: Mapping[str, object] | None = None,
        current_temporal_authority: Mapping[str, object] | None = None,
        picture_authority_required: bool = False,
        workflow_role: str | None = None,
    ) -> str:
        return self.format_to_result(
            spec,
            speaker_audio_tags=speaker_audio_tags,
            environment_authority=environment_authority,
            current_temporal_authority=current_temporal_authority,
            picture_authority_required=picture_authority_required,
            workflow_role=workflow_role,
        ).final_prompt
