"""Batch B2-R1E -- character-presence semantics + repair stability closure.

Covers the fix that makes ``present_subject_keys`` stable and deterministic
across LLM proposal -> quality validation -> quality repair -> execution
contract -> prompt compiler, per the B2-R1D diagnostic
(``acceptance_runs/phase_b2_r1d_presence_provenance_20260919T141329Z/``):

- a new, repairable quality-gate finding (``PRESENCE_CONSISTENCY`` stage,
  ``PRESENCE_REFERENCE_CONFLICT`` reason code) that detects a known/bound
  character referenced by name in purpose/story_intent while excluded from
  ``present_subject_keys``;
- a repair-scope lock in ``_preserve_locked_repair_fields`` that preserves
  ``present_subject_keys`` across a repair round NOT authorized by that
  finding, and allows it to change only when the round WAS authorized.

All fixtures use generic Character C / Character D naming -- never
Luca/Alberto -- per this batch's explicit no-hardcoding requirement
(``HARDCODED_LUCA_ALBERTO_LOGIC = FALSE``).
"""

from __future__ import annotations

import json

import pytest

from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
)
from h3_studio.planning.quality_gate import (
    validate_clip_quality,
    validate_present_subject_consistency,
)
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.planning.service import PlanningService, PlanningServiceError
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding

CHAR_C = SpeakerBinding(
    speaker_key="s1", subject_index=1, character_label="Character C",
    picture_slot_indexes=(1,), audio_slot_index=1,
)
CHAR_D = SpeakerBinding(
    speaker_key="s2", subject_index=2, character_label="Character D",
    picture_slot_indexes=(2,), audio_slot_index=2,
)


def _spec(**overrides: object) -> ClipSpec:
    payload: dict[str, object] = {
        "purpose": "share a discovery",
        "story_intent": "They continue toward the harbor together.",
        "style": "cinematic",
        "continuity": "continue",
        "camera": "medium",
        "actions": "The pair walk on.",
        "audio": "harbor ambience",
        "ending_state": "The scene holds.",
        "bindings": (CHAR_C, CHAR_D),
        "present_subject_keys": ("s1", "s2"),
    }
    payload.update(overrides)
    return ClipSpec.model_validate(payload)


def _packet(**overrides: object) -> StoryPacket:
    base: dict[str, object] = {
        "episode_title": "Episode", "act_title": "Act", "scene_title": "Scene",
        "beat_title": "Beat", "goal": "goal", "conflict": "conflict",
        "required_change": "change", "valid_speakers": ("s1", "s2"),
    }
    base.update(overrides)
    return StoryPacket(**base)


class FakeProvider:
    def __init__(self, contents: list[str]) -> None:
        self.contents = contents
        self.requests: list[LLMGenerationRequest] = []

    async def health(self) -> LLMHealth:
        return LLMHealth(available=True, provider="fake")

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        self.requests.append(request)
        return LLMGenerationResponse(content=self.contents.pop(0), model="fake")


def _payload_from_spec(spec: ClipSpec, **overrides: object) -> dict[str, object]:
    payload = spec.model_dump(mode="json")
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# Quality gate: PRESENCE_CONSISTENCY detection
# ---------------------------------------------------------------------------


def test_presence_reference_conflict_detected_for_excluded_but_named_character() -> None:
    spec = _spec(
        present_subject_keys=("s1",),
        story_intent="Character D leans in and nods along as they talk.",
    )
    errors = validate_present_subject_consistency(spec)
    assert errors, "excluded-but-named bound character must be flagged"
    assert "PRESENCE_REFERENCE_CONFLICT" in errors[0]

    report = validate_clip_quality(spec)
    assert report.stages["PRESENCE_CONSISTENCY"].status == "BLOCKING"
    assert not report.passed


def test_true_absent_test_pass() -> None:
    """Section 22: known/bound Character D intentionally offscreen, no
    model-facing visual reference -- must PASS, backend must not add her."""
    spec = _spec(
        present_subject_keys=("s1",),
        story_intent="Character C walks the harbor path alone.",
    )
    errors = validate_present_subject_consistency(spec)
    assert errors == []
    report = validate_clip_quality(spec)
    assert report.stages["PRESENCE_CONSISTENCY"].status == "PASS"
    assert spec.present_subject_keys == ("s1",)


def test_legitimate_offscreen_test_pass() -> None:
    """Section 26: previous ending had both; new Clip intentionally has
    Character D offscreen for the whole Clip, no leak -- PASS."""
    spec = _spec(
        present_subject_keys=("s1",),
        story_intent="Character C studies the tide charts by lamplight.",
        actions="Character C traces a line on the chart, unhurried.",
    )
    report = validate_clip_quality(spec)
    assert report.passed
    assert spec.present_subject_keys == ("s1",)


def test_silent_visible_character_test_pass() -> None:
    """Section 24: Character C speaks, Character D is visible but silent --
    both declared present, no active-speaker-only narrowing."""
    spec = _spec(
        present_subject_keys=("s1", "s2"),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="Look at that."),),
        first_speaker="s1",
        last_speaker="s1",
    )
    report = validate_clip_quality(spec)
    assert report.stages["PRESENCE_CONSISTENCY"].status == "PASS"
    assert "s2" in spec.present_subject_keys


def test_generic_character_fixtures_no_hardcoded_names() -> None:
    """Section 27: this suite uses only generic Character C / D fixtures."""
    labels = {CHAR_C.character_label, CHAR_D.character_label}
    assert labels == {"Character C", "Character D"}
    assert "Luca" not in labels and "Alberto" not in labels


# ---------------------------------------------------------------------------
# Repair loop: scope lock + targeted authorization
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unrelated_repair_preserves_present_subject_keys() -> None:
    """Section 19: a repair round triggered by a NON-presence issue
    (CLIPSPEC_BOUNDS here, standing in for TIMING_DENSITY) must not let the
    repaired proposal's narrowed present_subject_keys silently take effect."""
    initial = _spec(
        present_subject_keys=("s1", "s2"),
        story_intent="Character C and Character D study the chart together.",
        actions="x" * 1500,  # CLIPSPEC_FIELD_TOO_LONG: actions exceeds 1400 chars
    )
    repaired_payload = _payload_from_spec(
        initial,
        actions="Character C traces the chart while Character D watches.",
        present_subject_keys=("s1",),  # unauthorized narrowing attempt
    )
    provider = FakeProvider([
        json.dumps(_payload_from_spec(initial)),
        json.dumps(repaired_payload),
    ])
    packet = _packet()
    spec = await PlanningService(provider, max_repairs=1).plan(packet)

    assert tuple(spec.present_subject_keys) == ("s1", "s2"), (
        "unrelated repair must not drift present_subject_keys"
    )
    assert len(provider.requests) == 2


@pytest.mark.asyncio
async def test_presence_repair_include_test_pass() -> None:
    """Section 20: initial proposal excludes Character D while story intent
    depicts her; repair adds her to present_subject_keys -- allowed."""
    initial = _spec(
        present_subject_keys=("s1",),
        story_intent="Character D leans in and nods along as they talk.",
    )
    repaired_payload = _payload_from_spec(initial, present_subject_keys=("s1", "s2"))
    provider = FakeProvider([
        json.dumps(_payload_from_spec(initial)),
        json.dumps(repaired_payload),
    ])
    spec = await PlanningService(provider, max_repairs=1).plan(_packet())

    assert tuple(spec.present_subject_keys) == ("s1", "s2")
    assert len(provider.requests) == 2


@pytest.mark.asyncio
async def test_presence_repair_absent_test_pass() -> None:
    """Section 21: repair decides Character D is genuinely absent -- keeps
    present_subject_keys narrow AND removes the presence-implying prose
    reference so no leak remains."""
    initial = _spec(
        present_subject_keys=("s1",),
        story_intent="Character D leans in and nods along as they talk.",
    )
    repaired_payload = _payload_from_spec(
        initial,
        story_intent="Character C studies the chart alone.",
        present_subject_keys=("s1",),
    )
    provider = FakeProvider([
        json.dumps(_payload_from_spec(initial)),
        json.dumps(repaired_payload),
    ])
    spec = await PlanningService(provider, max_repairs=1).plan(_packet())

    assert tuple(spec.present_subject_keys) == ("s1",)
    assert "Character D" not in spec.story_intent
    assert len(provider.requests) == 2


@pytest.mark.asyncio
async def test_presence_repair_bounded_fails_safely() -> None:
    """Section 28: if the presence conflict is never resolved within the
    existing bounded repair budget, planning fails safely (never submits)."""
    initial = _spec(
        present_subject_keys=("s1",),
        story_intent="Character D leans in and nods along as they talk.",
    )
    # Repair output still conflicts (same unresolved contradiction).
    provider = FakeProvider([
        json.dumps(_payload_from_spec(initial)),
        json.dumps(_payload_from_spec(initial)),
    ])
    with pytest.raises(PlanningServiceError):
        await PlanningService(provider, max_repairs=1).plan(_packet())


def test_unknown_character_leak_still_blocks() -> None:
    """Section 8/23: an unbound/unknown speaker is a hard validation
    failure -- rejected at schema construction, before the presence-repair
    mechanism (or any quality-gate stage) ever runs, so it can never be
    legitimized by presence repair."""
    with pytest.raises(ValueError, match="unbound speaker"):
        _spec(
            bindings=(CHAR_C,),
            present_subject_keys=("s1", "unknown_char"),
            dialogue_turns=(DialogueTurn(order=1, speaker_key="unknown_char", text="Hello."),),
            first_speaker="unknown_char",
            last_speaker="unknown_char",
        )


def test_continue_silent_listener_pass() -> None:
    """Section 25: previous approved ending visibly contains both
    characters; the new CONTINUE proposal keeps both present even though
    only Character C speaks this Clip."""
    packet = _packet(
        clip_index=2,
        canonical_history=(
            {"actual_ending_state": {"present_subject_keys": ["s1", "s2"]}},
        ),
        recent_accepted_clips=(
            {"actual_ending_state": {"present_subject_keys": ["s1", "s2"]}},
        ),
    )
    spec = _spec(
        continuity="continues directly from the previous moment",
        present_subject_keys=("s1", "s2"),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="Look at that."),),
        first_speaker="s1",
        last_speaker="s1",
    )
    report = validate_clip_quality(spec, packet)
    assert report.stages["PRESENCE_CONSISTENCY"].status == "PASS"
    assert tuple(spec.present_subject_keys) == ("s1", "s2")
