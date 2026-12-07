"""H3 HYBRID PROMPT COMPOSER V3 -- real request-path integration.

Proves `H3_TIMELINE_FIRST_HYBRID_REF2VA_V3` is reachable through the SAME
real production preparation service (`candidate_adapter.build_candidate_
generation_request`) a normal Candidate would use -- not a qualification-
only bypass script -- and that T2-H0A's server-side origin gate
(`production/contract.evaluate_production_contract`) verifies it via
deterministic re-finalization only, never re-invoking the (stochastic)
Composer. Uses only `FakePromptComposer` via dependency injection -- never
requires a live Qwen/llama-server.
"""

from __future__ import annotations

import uuid

import pytest

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.candidate_adapter import build_candidate_generation_request
from h3_studio.planning.h3_execution_prompt import H3_OFFICIAL_CLEAN_REF2VA_V1
from h3_studio.planning.prompt_composition_v3 import (
    H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
    FakePromptComposer,
)
from h3_studio.planning.quality_gate import ClipQualityGateError
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.director import ShotIntent, SpatialBlockingIntent
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.workflows.injector import ReferenceInjection

A = SpeakerBinding(
    speaker_key="zara",
    subject_index=1,
    character_label="Zara",
    picture_slot_indexes=(1,),
    audio_slot_index=1,
)
B = SpeakerBinding(
    speaker_key="mo",
    subject_index=2,
    character_label="Mo",
    picture_slot_indexes=(2,),
    audio_slot_index=2,
)


def _spec(*, with_listener_behavior: bool = True) -> ClipSpec:
    return ClipSpec(
        purpose="qualification fixture",
        story_intent="Zara shares an honest account with Mo.",
        style="Stylized 3D animation, late golden-hour light.",
        continuity="Remain in the same harbor geography with the same clothing, props, and environment.",
        camera="A restrained medium two-shot holding both subjects readable.",
        actions="Zara gestures toward the harbor.",
        audio="Harbor water and light wind.",
        ending_state="Zara and Mo settle into the ending composition.",
        bindings=(A, B),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="I kept the old compass beside me through storms.",
                listener_behavior=(
                    "Mo watches with relaxed closed lips." if with_listener_behavior else ""
                ),
            ),
        ),
        first_speaker="zara",
        last_speaker="zara",
    )


def _references() -> tuple[ReferenceInjection, ...]:
    return (
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"
        ),
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, input_path="mo.png"),
        ReferenceInjection(slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, input_path="zara.wav"),
    )


def _packet(*, valid_speakers: tuple[str, ...] = ("zara", "mo")) -> StoryPacket:
    """Minimal real StoryPacket supplying a resolved effective_new_footage_sec
    -- required since V3 fails closed (V3_EFFECTIVE_FOOTAGE_UNRESOLVED) rather
    than silently defaulting to a zero-second speech budget."""
    return StoryPacket(
        episode_title="Fixture Episode",
        act_title="Act",
        scene_title="Scene",
        beat_title="Beat",
        goal="goal",
        conflict="conflict",
        required_change="change",
        valid_speakers=valid_speakers,
        speech_production_envelope={"effective_new_footage_sec": 5.17},
    )


async def _build_request(**overrides: object):
    kwargs: dict[str, object] = dict(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=_spec(),
        seed=9401,
        output_prefix="video/clip_001/candidate_001",
        latent_prefix="latent/clip",
        packet=_packet(),
        references=_references(),
        prompt_profile=H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
        v3_composer=FakePromptComposer(),
        v3_composer_policy_text="TIMELINE_FIRST_POLICY_V1",
    )
    kwargs.update(overrides)
    return await build_candidate_generation_request(**kwargs)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# candidate_adapter.py real-path wiring
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v3_profile_reaches_real_candidate_generation_request() -> None:
    """V3 is reachable through the SAME real service a normal Candidate
    uses -- no qualification-only bypass."""
    request = await _build_request()
    assert "<d>[English] I kept the old compass beside me through storms.</d>" in request.prompt
    assert request.prompt.count("<d>") == 1
    assert request.quality_gate_json["prompt_profile"] == H3_TIMELINE_FIRST_HYBRID_REF2VA_V3
    frozen = request.quality_gate_json["v3_frozen_composition"]
    assert frozen["composer_policy_sha256"]
    assert frozen["temporal_plan_canonical_sha256"]
    assert frozen["composition_packet_canonical_sha256"]


@pytest.mark.asyncio
async def test_v1_v2_profiles_completely_unaffected_by_v3_branch() -> None:
    """V1's own real path (the default profile) must be byte-for-byte
    unchanged by the new V3 branch -- purely additive, explicit opt-in."""
    request = await _build_request(
        prompt_profile=H3_OFFICIAL_CLEAN_REF2VA_V1, v3_composer=None, v3_composer_policy_text=None
    )
    assert request.quality_gate_json["prompt_profile"] == H3_OFFICIAL_CLEAN_REF2VA_V1
    assert request.quality_gate_json["v3_frozen_composition"] is None


@pytest.mark.asyncio
async def test_v3_without_composer_fails_closed_no_silent_default() -> None:
    """No hidden Qwen dependency and no silent fake-composer-in-production:
    selecting V3 without an explicit composer must fail loudly."""
    with pytest.raises(ClipQualityGateError, match="V3_COMPOSER_NOT_SUPPLIED"):
        await _build_request(v3_composer=None, v3_composer_policy_text=None)


@pytest.mark.asyncio
async def test_v3_insufficient_coverage_replans_before_any_composer_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real-path proof (not just the isolated module's own unit test) that
    TEMPORAL_PERFORMANCE_REPLAN_REQUIRED propagates through
    candidate_adapter.py with the Composer never invoked. The real
    projector's own coverage math (short dialogue + real authorized
    surrounding content vs. a genuine gap) is already exercised directly
    in test_h3_prompt_composition_v3.py's
    test_real_projector_short_dialogue_no_post_dialogue_coverage_replans;
    this test's job is proving the WIRING -- that a replan signal reaches
    ClipQualityGateError with the Composer never invoked -- so the
    coverage evaluator is monkeypatched to fail deterministically rather
    than fighting the projector's real fallback-coverage behavior (every
    well-formed ClipSpec's reaction/ending beats fall back to
    spec.continuity/spec.ending_state, so triggering a genuine gap through
    ClipSpec construction alone would require an artificially large
    target duration that isn't reachable from this call site without a
    full StoryPacket)."""
    from h3_studio.planning import prompt_composition_v3

    def _always_insufficient(
        plan: object, *, max_gap_sec: float = 0.75
    ) -> prompt_composition_v3.TemporalCoverageResult:
        return prompt_composition_v3.TemporalCoverageResult(
            covered=False,
            reason="INSUFFICIENT_TEMPORAL_EVENT_COVERAGE",
            uncovered_intervals=((0.0, 5.0),),
        )

    monkeypatch.setattr(
        prompt_composition_v3, "evaluate_temporal_event_coverage", _always_insufficient
    )

    class _CountingComposer:
        def __init__(self) -> None:
            self.calls = 0

        async def compose(self, packet, *, repair_errors: tuple[str, ...] = ()):
            self.calls += 1
            raise AssertionError("Composer must not be called when coverage is insufficient")

    composer = _CountingComposer()
    with pytest.raises(ClipQualityGateError, match="V3_TEMPORAL_PERFORMANCE_REPLAN_REQUIRED"):
        await _build_request(v3_composer=composer)
    assert composer.calls == 0


@pytest.mark.asyncio
async def test_v3_multi_turn_a_to_b_to_a_through_real_path() -> None:
    spec = ClipSpec(
        purpose="qualification fixture",
        story_intent="Kira and Denny debate the route.",
        style="Stylized 3D animation.",
        continuity="Remain on the same forest trail.",
        camera="Static two-shot.",
        actions="Kira stops and turns to face Denny.",
        audio="Wind through the trees.",
        ending_state="Both continue walking down the trail.",
        bindings=(
            SpeakerBinding(
                speaker_key="p1",
                subject_index=1,
                character_label="Kira",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
            SpeakerBinding(
                speaker_key="p2",
                subject_index=2,
                character_label="Denny",
                picture_slot_indexes=(2,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="p1",
                language="English",
                text="We should turn back now.",
                listener_behavior="Denny frowns, considering.",
            ),
            DialogueTurn(
                order=2,
                speaker_key="p2",
                language="English",
                text="Not yet, I can still see the trail.",
                listener_behavior="Kira crosses her arms, unconvinced.",
            ),
            DialogueTurn(
                order=3,
                speaker_key="p1",
                language="English",
                text="Fine, ten more minutes.",
                listener_behavior="Denny nods and starts walking.",
            ),
        ),
        first_speaker="p1",
        last_speaker="p1",
    )
    request = await _build_request(
        spec=spec,
        packet=StoryPacket(
            episode_title="Fixture Episode",
            act_title="Act",
            scene_title="Scene",
            beat_title="Beat",
            goal="goal",
            conflict="conflict",
            required_change="change",
            valid_speakers=("p1", "p2"),
            # 3 turns / 17 words need more than the single-turn default
            # footage -- matches the 12.0s used for the equivalent
            # multi-turn fixture in test_h3_prompt_composition_v3.py.
            speech_production_envelope={"effective_new_footage_sec": 12.0},
        ),
        references=(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="kira.png"
            ),
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, input_path="denny.png"
            ),
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, input_path="kira.wav"
            ),
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.AUDIO, slot_index=2, input_path="denny.wav"
            ),
        ),
    )
    assert request.prompt.count("<d>") == 3
    assert "We should turn back now." in request.prompt
    assert "Not yet, I can still see the trail." in request.prompt
    assert "Fine, ten more minutes." in request.prompt


def _no_dialogue_spec(*, music_intent: str | None = None) -> ClipSpec:
    return ClipSpec(
        purpose="qualification fixture",
        story_intent="Zara walks alone.",
        style="Stylized 3D animation.",
        continuity="Zara's boots crunch along the gravel trail as she walks steadily forward.",
        camera="Static shot.",
        actions="Zara walks along the trail.",
        audio="Wind through the trees.",
        music_intent=music_intent,
        ending_state="Zara pauses at the trail's bend and looks toward the horizon.",
        bindings=(A,),
        dialogue_turns=(),
    )


@pytest.mark.asyncio
async def test_v3_no_dialogue_ambience_through_real_path() -> None:
    """Directive "V3 PRODUCTION ENGINE COMPLETENESS CLOSURE" Sec. 2/4 case
    A: true NO_DIALOGUE (zero dialogue_turns, zero intentional_vocal_events)
    is now a first-class V3 shape through the SAME real production
    preparation service -- 0 DialogueEvents, 0 dialogue placeholders, 0
    final <d> blocks, 0 Sx, 0 Character voice Audio references."""
    request = await _build_request(spec=_no_dialogue_spec(), references=_references()[:1])
    assert request.prompt.count("<d>") == 0
    assert "(S1)" not in request.prompt
    assert "<Audio" not in request.prompt
    assert "[[" not in request.prompt and "]]" not in request.prompt
    frozen = request.quality_gate_json["v3_frozen_composition"]
    assert frozen["composition_packet_canonical_sha256"]
    assert frozen["frozen_packet"]["dialogue_events"] == []
    assert frozen["frozen_packet"]["has_audio_reference"] is False


@pytest.mark.asyncio
async def test_v3_no_dialogue_ambience_and_music_through_real_path() -> None:
    """Directive Sec. 4 case B: NO_DIALOGUE + ambience + non-diegetic
    music -- music_intent flows through the real projector/packet
    unmodified, still zero dialogue authority."""
    request = await _build_request(
        spec=_no_dialogue_spec(music_intent="Gentle instrumental strings, slow tempo."),
        references=_references()[:1],
    )
    assert request.prompt.count("<d>") == 0
    assert "Gentle instrumental strings" in request.prompt
    assert "non_diegetic_music:\nGentle instrumental strings, slow tempo." in request.prompt


@pytest.mark.asyncio
async def test_v1_no_dialogue_path_unaffected_by_v3_branch_no_dialogue() -> None:
    """Non-regression companion to the two V3 NO_DIALOGUE tests above:
    the same fixture shape through V1's own unaffected path."""
    request = await _build_request(
        spec=_no_dialogue_spec(),
        references=_references()[:1],
        prompt_profile=H3_OFFICIAL_CLEAN_REF2VA_V1,
        v3_composer=None,
        v3_composer_policy_text=None,
    )
    assert request.prompt.count("<d>") == 0
    assert request.quality_gate_json["v3_frozen_composition"] is None


@pytest.mark.asyncio
async def test_v1_no_dialogue_path_unaffected_by_v3_branch() -> None:
    """Non-regression: V1's own NO_DIALOGUE (SILENT-mode) path must keep
    working exactly as before -- proves the V3 branch didn't disturb it."""
    spec = ClipSpec(
        purpose="qualification fixture",
        story_intent="Zara walks alone.",
        style="Stylized 3D animation.",
        continuity="Remain on the trail.",
        camera="Static shot.",
        actions="Zara walks along the trail.",
        audio="Wind through the trees.",
        ending_state="Zara continues walking.",
        bindings=(A,),
        dialogue_turns=(),
    )
    request = await _build_request(
        spec=spec,
        references=_references()[:1],
        prompt_profile=H3_OFFICIAL_CLEAN_REF2VA_V1,
        v3_composer=None,
        v3_composer_policy_text=None,
    )
    assert "<d>" not in request.prompt
    assert request.quality_gate_json["prompt_profile"] == H3_OFFICIAL_CLEAN_REF2VA_V1


@pytest.mark.asyncio
async def test_v3_spatial_crossing_identity_stays_character_keyed_not_screen_side() -> None:
    """Plan directive Sec. 15-16: Kira (Subject 1) starts LEFT, Denny
    (Subject 2) starts RIGHT; SpatialBlockingIntent describes them crossing
    (motion_action) so their screen positions reverse over the course of
    the shot, while A->B->A dialogue continues. Real per-beat spatial
    dynamism (a distinct blocking state per beat/time) is NOT yet modelled
    -- packet.camera_intent is one resolved prose string per Clip, same as
    V1/V2 -- so this proves the real invariant the architecture DOES
    already guarantee: Character=Subject=speaker-ID=Audio=mouth identity
    resolution for every <d> event is always speaker_key-keyed, never
    derived from the blocking/position prose, regardless of which side of
    the frame that prose describes either Character as being on before or
    after the crossing.
    """
    shot_intent = ShotIntent(
        shot_purpose="COVERAGE",
        start_framing="A wide two-shot with both subjects visible",
        end_framing="A wide two-shot with both subjects visible, positions reversed",
        camera_movement="STATIC",
        subjects_framed=("Kira", "Denny"),
    )
    blocking = (
        SpatialBlockingIntent(
            subject_index=1,
            horizontal_zone="LEFT",
            motion_action="crosses toward the right side of frame as they speak",
        ),
        SpatialBlockingIntent(
            subject_index=2,
            horizontal_zone="RIGHT",
            motion_action="crosses toward the left side of frame as they speak",
        ),
    )
    spec = ClipSpec(
        purpose="qualification fixture",
        story_intent="Kira and Denny cross paths while debating the route.",
        style="Stylized 3D animation.",
        continuity="Remain on the same forest trail.",
        camera="Static two-shot.",
        actions="Kira stops and turns to face Denny.",
        audio="Wind through the trees.",
        ending_state="Both continue walking down the trail, positions swapped.",
        bindings=(
            SpeakerBinding(
                speaker_key="p1",
                subject_index=1,
                character_label="Kira",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
            SpeakerBinding(
                speaker_key="p2",
                subject_index=2,
                character_label="Denny",
                picture_slot_indexes=(2,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="p1",
                language="English",
                text="We should turn back now.",
                listener_behavior="Denny frowns, considering.",
            ),
            DialogueTurn(
                order=2,
                speaker_key="p2",
                language="English",
                text="Not yet, I can still see the trail.",
                listener_behavior="Kira crosses her arms, unconvinced.",
            ),
            DialogueTurn(
                order=3,
                speaker_key="p1",
                language="English",
                text="Fine, ten more minutes.",
                listener_behavior="Denny nods and starts walking.",
            ),
        ),
        first_speaker="p1",
        last_speaker="p1",
        shot_intent=shot_intent,
        spatial_blocking=blocking,
    )
    request = await _build_request(
        spec=spec,
        packet=StoryPacket(
            episode_title="Fixture Episode",
            act_title="Act",
            scene_title="Scene",
            beat_title="Beat",
            goal="goal",
            conflict="conflict",
            required_change="change",
            valid_speakers=("p1", "p2"),
            speech_production_envelope={"effective_new_footage_sec": 12.0},
        ),
        references=(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="kira.png"
            ),
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, input_path="denny.png"
            ),
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, input_path="kira.wav"
            ),
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.AUDIO, slot_index=2, input_path="denny.wav"
            ),
        ),
    )
    prompt = request.prompt

    # Spatial-blocking prose reached the real prompt (proves SpatialBlockingIntent
    # is actually wired into V3's camera_intent, not silently dropped).
    assert "Blocking:" in prompt
    assert "crosses toward the right side of frame" in prompt
    assert "crosses toward the left side of frame" in prompt
    # Blocking prose refers to Subjects by stable subject_index, never by
    # raw Character name -- position is scene state described about an
    # identity selector, not identity itself.
    assert "Subject 1" in prompt
    assert "Subject 2" in prompt

    # Regardless of the crossing described in the blocking prose, every
    # <d> event is correctly speaker-keyed: turn 1 and 3 (p1/Kira/Subject 1)
    # say the p1 lines, turn 2 (p2/Denny/Subject 2) says the p2 line -- the
    # architecture never lets "who is on which side" leak into "who is
    # speaking".
    assert prompt.count("<d>") == 3
    turn1_pos = prompt.index("We should turn back now.")
    turn2_pos = prompt.index("Not yet, I can still see the trail.")
    turn3_pos = prompt.index("Fine, ten more minutes.")
    assert turn1_pos < turn2_pos < turn3_pos

    # The dialogue-adjacent speaker binding for turn 1/3 must reference
    # Subject 1 (Kira/p1); turn 2 must reference Subject 2 (Denny/p2) --
    # verified by finding the nearest "<Subject N>" token immediately
    # preceding each <d> block in detailed_description, not merely
    # anywhere in the prompt (which subject_definitions would also match).
    detailed = prompt[prompt.index("detailed_description:"):]

    def _subject_immediately_before(text: str, needle: str) -> str:
        idx = text.index(needle)
        prefix = text[:idx]
        subj_idx = prefix.rfind("<Subject")
        assert subj_idx != -1
        return prefix[subj_idx : subj_idx + len("<Subject N>")]

    assert _subject_immediately_before(detailed, "We should turn back now.") == "<Subject 1>"
    assert (
        _subject_immediately_before(detailed, "Not yet, I can still see the trail.")
        == "<Subject 2>"
    )
    assert _subject_immediately_before(detailed, "Fine, ten more minutes.") == "<Subject 1>"


@pytest.mark.asyncio
async def test_v3_candidate_generation_boundary_rejects_plan_violating_closure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """17: candidate_adapter boundary fails closed if temporal plan violates dialogue closure invariant."""
    import h3_studio.planning.prompt_composition_v3 as v3_module
    from h3_studio.planning.prompt_composition_v3 import TemporalBeat, TemporalPerformancePlan

    bad_plan = TemporalPerformancePlan(
        target_duration_sec=5.17,
        beats=(
            TemporalBeat(
                beat_id="opening", order=10, kind="OPENING_STATE",
                authority_source_type="Test", authority_source_key="t",
                feasibility_window_sec=(0.0, 1.0), description="opening",
            ),
            TemporalBeat(
                beat_id="dialogue_1", order=100, kind="DIALOGUE_EVENT",
                authority_source_type="Test", authority_source_key="t",
                dialogue_turn_order=1, feasibility_window_sec=(1.0, 3.0),
                description="dialogue",
            ),
            # Missing closure!
            TemporalBeat(
                beat_id="ending", order=200, kind="ENDING_STATE",
                authority_source_type="Test", authority_source_key="t",
                feasibility_window_sec=(3.0, 5.17), description="ending",
            ),
        ),
    )
    monkeypatch.setattr(
        v3_module, "project_temporal_performance_plan_from_clip_spec", lambda *a, **kw: bad_plan
    )
    with pytest.raises(ClipQualityGateError, match=r"V3_PROJECTOR_ERROR.*DIALOGUE_CLOSURE_MISSING"):
        await _build_request()

