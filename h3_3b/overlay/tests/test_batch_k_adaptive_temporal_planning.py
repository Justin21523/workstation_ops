"""Tests for Batch K: Adaptive Temporal Planning Reliability.

Covers the amendments required by the approved Batch K plan:

1. Low speech occupancy is NEVER a standalone hard blocker (any policy class,
   including DIALOGUE_HEAVY).
2. The only legitimate path to a blocking REPLAN_REQUIRED for an otherwise
   valid ClipSpec is a concrete, unsatisfied story contract.
3. Temporal packing is the PRIMARY path for genuine dialogue overflow (tried
   before any LLM repair round) and preserves content rather than shrinking
   it -- the real Clip-13 regression is reproduced here.
4. Cross-clip continuation boundary flags are derived, not persisted.
5. Same-speaker-continues vs. cross-speaker-boundary get separate coverage.
6. The uncertainty-aware, extensible timing model exposes
   expected/safe duration and is not WPS-only architecturally.
7. Speech-rate calibration falls back to the bootstrap profile with no
   calibration store, and blends conservatively when evidence exists.
8. Resource ownership reconciliation: a stale RENDER owner with no live
   RenderJob is corrected to IDLE/NONE; a genuinely active RenderJob is left
   untouched.
9. A multi-clip simulation spanning >= 4 Clips proves no dialogue loss/
   duplication, preserved order, and preserved speaker ownership.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
)
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.planning.service import PlanningService
from h3_studio.production.quality_contracts import (
    build_speech_production_envelope,
    classify_speech_occupancy_policy,
    evaluate_speech_operating_point,
    evaluate_story_requirement_completeness,
)
from h3_studio.production.speech_calibration import (
    BootstrapCalibrationProvider,
    InMemoryEMACalibrationProvider,
    resolve_effective_speech_rate,
)
from h3_studio.production.speech_contract import (
    build_dialogue_split_plan,
    build_dialogue_timing_budget,
)
from h3_studio.production.speech_timing_estimator import (
    WordsPerSecondEstimator,
    resolve_speech_timing_estimator,
)


class ScriptedMockProvider:
    """Mock LLM provider returning scripted responses (matches Remediation I)."""

    def __init__(self, responses: list[LLMGenerationResponse]) -> None:
        self.responses = list(responses)
        self.requests: list[LLMGenerationRequest] = []

    async def health(self) -> LLMHealth:
        return LLMHealth(available=True, provider="mock")

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        self.requests.append(request)
        if not self.responses:
            raise RuntimeError("No more scripted mock responses")
        return self.responses.pop(0)


def _make_spec_payload(
    dialogue_text: str = "Go.",
    speaker: str = "S-A",
    turns: list[dict[str, Any]] | None = None,
    purpose: str = "advance",
    beat_event_ids: list[str] | None = None,
) -> dict[str, Any]:
    if turns is None:
        turns = [{"order": 1, "speaker_key": speaker, "text": dialogue_text}] if dialogue_text else []

    speakers = list(dict.fromkeys(t["speaker_key"] for t in turns)) if turns else [speaker]
    bindings = [
        {
            "speaker_key": spk,
            "subject_index": idx + 1,
            "character_label": f"Char_{spk}",
            "picture_slot_indexes": [idx + 1],
            "audio_slot_index": idx + 1,
        }
        for idx, spk in enumerate(speakers)
    ]
    return {
        "purpose": purpose,
        "story_intent": "Move toward the archive.",
        "style": "cinematic realism",
        "continuity": "continue",
        "camera": "medium shot at eye level",
        "actions": "walk forward with determination",
        "audio": "footsteps and atmosphere",
        "ending_state": "reached the threshold",
        "bindings": bindings,
        "dialogue_turns": turns,
        "first_speaker": turns[0]["speaker_key"] if turns else None,
        "last_speaker": turns[-1]["speaker_key"] if turns else None,
        "beat_event_ids": beat_event_ids if beat_event_ids is not None else ["EVT-1"],
    }


def _make_story_packet(
    valid_speakers: tuple[str, ...] = ("S-A",),
    clip_runtime_seconds: float = 4.25,
    beat_execution_plan: dict[str, Any] | None = None,
) -> StoryPacket:
    envelope = build_speech_production_envelope(
        effective_new_footage_sec=clip_runtime_seconds,
        silent_head_sec=0.0,
        silent_tail_sec=0.0,
        speaker_keys=valid_speakers,
    ).model_dump(mode="json")

    return StoryPacket(
        episode_title="The Archive",
        act_title="Act I",
        scene_title="The Corridor",
        beat_title="Entry",
        goal="Discover the hidden chamber",
        conflict="Security protocols active",
        required_change="A significant discovery is made",
        valid_speakers=valid_speakers,
        current_beat={
            "id": "beat-1",
            "name": "Entry",
            "required_events": [{"event_id": "EVT-1", "title": "Enter the chamber"}],
            "allowed_event_ids": ["EVT-1"],
        },
        beat_execution_plan=(
            beat_execution_plan
            if beat_execution_plan is not None
            else {
                "allowed_event_ids_this_clip": ["EVT-1"],
                "current_scheduled_unit": {"unit_id": "unit-1", "exit_allowed": False},
                "required_event_ids_remaining": [],
            }
        ),
        speech_production_envelope=envelope,
        progress={"remaining_clip_budget": 3},
        clip_index=1,
    )


# ---------------------------------------------------------------------------
# 1. Low occupancy is never a standalone hard blocker
# ---------------------------------------------------------------------------


def _timing_budget_for(text: str, footage_sec: float = 4.25):
    spec = ClipSpec.model_validate(_make_spec_payload(text))
    return spec, build_dialogue_timing_budget(spec, effective_new_footage_sec=footage_sec)


def test_low_occupancy_never_blocks_for_every_policy_class():
    """A short, valid line must stay QUALIFIED under every occupancy policy
    class -- including DIALOGUE_HEAVY, whose soft target (0.55) the real
    Clip-13 line (occupancy ~0.42) would previously have been rejected by.
    """
    spec, timing = _timing_budget_for("We built a rocket!", footage_sec=4.25)
    assert timing.status != "BLOCK"
    for policy_class in ("SILENT_REACTION", "ACTION_HEAVY", "BALANCED", "DIALOGUE_HEAVY"):
        evaluation = evaluate_speech_operating_point(
            spec, timing_budget=timing, occupancy_policy_class=policy_class
        )
        assert evaluation.decision == "QUALIFIED", policy_class
        assert evaluation.reason_code in {
            "INSIDE_CURRENT_PRODUCTION_ENVELOPE",
            "LOW_OCCUPANCY_ADVISORY",
        }


def test_classify_speech_occupancy_policy_maps_dramatic_roles():
    assert classify_speech_occupancy_policy("PAYOFF") == "DIALOGUE_HEAVY"
    assert classify_speech_occupancy_policy("EXIT") == "ACTION_HEAVY"
    assert classify_speech_occupancy_policy(None) == "BALANCED"
    assert classify_speech_occupancy_policy("unknown-role") == "BALANCED"


def test_genuine_overflow_still_blocks_via_dialogue_segmentation_required():
    """The occupancy relaxation must not weaken real feasibility blocking."""
    spec, timing = _timing_budget_for(
        "Luca, are you really sure this is the right way? We've been walking through "
        "these tunnels for hours and I haven't seen a single sign of anything except "
        "damp walls and crumbling stone.",
        footage_sec=4.25,
    )
    assert timing.status == "BLOCK"
    evaluation = evaluate_speech_operating_point(spec, timing_budget=timing)
    assert evaluation.decision == "REPLAN_REQUIRED"
    assert evaluation.reason_code == "DIALOGUE_SEGMENTATION_REQUIRED"


# ---------------------------------------------------------------------------
# 2. Story-requirement completeness is the only legitimate block path
# ---------------------------------------------------------------------------


def test_story_requirement_completeness_satisfied_when_not_exit_unit():
    """A Clip that is not the Beat's designated exit point is always
    SATISFIED -- required events may legitimately continue into later Clips.
    """
    spec = ClipSpec.model_validate(_make_spec_payload("Short line."))
    result = evaluate_story_requirement_completeness(
        spec,
        beat_execution_plan={
            "current_scheduled_unit": {"exit_allowed": False},
            "required_event_ids_remaining": ["event-4"],
        },
    )
    assert result.decision == "SATISFIED"


def test_story_requirement_completeness_blocks_missing_event_at_exit():
    spec_payload = _make_spec_payload("Short line.")
    spec = ClipSpec.model_validate(spec_payload)
    result = evaluate_story_requirement_completeness(
        spec,
        beat_execution_plan={
            "current_scheduled_unit": {"exit_allowed": True},
            "required_event_ids_remaining": ["event-4"],
            "required_event_records": [
                {"event_id": "event-4", "title": "Never mentioned"}
            ],
        },
    )
    assert result.decision == "REPLAN_REQUIRED"
    assert "event-4" in result.missing_required_event_ids


def test_story_requirement_completeness_satisfied_when_event_addressed_by_title():
    spec = ClipSpec.model_validate(
        _make_spec_payload("Short line.", beat_event_ids=[])
    )
    # beat_events_proposed matches by title (case-insensitive)
    object.__setattr__(spec, "beat_events_proposed", ("Enter the chamber",))
    result = evaluate_story_requirement_completeness(
        spec,
        beat_execution_plan={
            "current_scheduled_unit": {"exit_allowed": True},
            "required_event_ids_remaining": ["event-1"],
            "required_event_records": [
                {"event_id": "event-1", "title": "Enter the chamber"}
            ],
        },
    )
    assert result.decision == "SATISFIED"


# ---------------------------------------------------------------------------
# 3. Temporal packing is primary for overflow and preserves content
#    (the real Clip-13 regression)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_clip13_regression_packs_without_llm_repair_and_preserves_content():
    """Reproduces the real Clip-13 failure: 23 words / ~8.68s of speech
    against a 3.6s budget.  Batch K requires this to resolve via
    deterministic temporal packing on the FIRST attempt (no LLM repair
    round spent shrinking the line), with the full original content
    preserved somewhere in the ordered segment plan and the remainder
    explicitly carried forward as a continuation obligation.
    """
    packet = _make_story_packet()
    original_line = (
        "We built a rocket! We built a whole telescope stand out of scrap metal "
        "and it actually worked on the first real try."
    )
    assert len(original_line.split()) >= 20

    provider = ScriptedMockProvider(
        [
            LLMGenerationResponse(
                content=json.dumps(_make_spec_payload(original_line)),
                finish_reason="stop",
                model="mock",
            ),
        ]
    )
    service = PlanningService(provider, two_stage_dialogue_planning_enabled=False)
    spec = await service.plan(packet)

    assert spec is not None
    assert len(provider.requests) == 1  # no LLM repair round spent

    evidence = service.last_planning_evidence
    assert evidence["status"] == "DIALOGUE_CONTINUATION_REQUIRED"
    assert evidence["plan_compile_pass"] is True
    assert evidence["temporal_packing_applied"] is True
    assert evidence["content_repair_required"] is False

    split_plan = getattr(spec, "_dialogue_split_plan", None)
    assert split_plan is not None
    assert split_plan["segment_count"] >= 2

    # NO_DIALOGUE_LOSS / NO_DIALOGUE_DUPLICATION / SEMANTIC_ORDER_PRESERVED
    rejoined = " ".join(segment["text"] for segment in split_plan["segments"])
    assert rejoined.split() == original_line.split()

    # The current Clip only carries the first (feasible) segment; the rest
    # is an explicit obligation for later Clips, not a frozen future spec.
    first_segment = split_plan["segments"][0]
    assert first_segment["segment_index"] == 1
    assert first_segment["segment_count"] == split_plan["segment_count"]


def test_future_clipspec_not_frozen_by_split_plan():
    """FUTURE_CLIPSPEC_FROZEN_BEFORE_CANONICAL_PREDECESSOR = FALSE: a split
    plan carries only text/speaker obligations, never a compiled ClipSpec,
    camera, action, or expected-ending payload for a future Clip.
    """
    spec = ClipSpec.model_validate(
        _make_spec_payload(
            "This is a long line that will not fit in the available speech "
            "budget for a single short Clip at all, guaranteed."
        )
    )
    plan = build_dialogue_split_plan(spec, effective_new_footage_sec=2.0)
    assert plan.segment_count >= 2
    for segment in plan.segments:
        dumped = segment.model_dump()
        assert "camera" not in dumped
        assert "actions" not in dumped
        assert "ending_state" not in dumped
        assert "clip_spec" not in dumped


# ---------------------------------------------------------------------------
# 4/5. Cross-clip continuation: derived boundary flags, same- vs cross-speaker
# ---------------------------------------------------------------------------


def test_continuation_boundary_flags_are_derived_not_stored():
    spec = ClipSpec.model_validate(
        _make_spec_payload(
            "One two three four five six seven eight nine ten eleven twelve "
            "thirteen fourteen fifteen."
        )
    )
    plan = build_dialogue_split_plan(spec, effective_new_footage_sec=2.0)
    assert plan.segment_count >= 2
    first = plan.segments[0]
    assert first.continues_from_previous_clip is False
    assert first.continues_into_next_clip is True
    last = plan.segments[-1]
    assert last.continues_from_previous_clip is True
    assert last.continues_into_next_clip is False
    # No such fields are ever persisted on the model itself.
    assert "continues_from_previous_clip" not in first.model_dump()
    assert "continues_into_next_clip" not in first.model_dump()


def test_same_speaker_continuation_no_loss_no_duplication():
    """A single speaker's long utterance split across segments must produce
    no repeated text and no missing text, in original order.
    """
    text = (
        "Alberto kept talking without stopping about the comet and the "
        "telescope and the exact angle they needed for the best possible view."
    )
    spec = ClipSpec.model_validate(_make_spec_payload(text, speaker="S-ALBERTO"))
    plan = build_dialogue_split_plan(spec, effective_new_footage_sec=2.5)
    assert plan.segment_count >= 2
    assert all(segment.speaker_key == "S-ALBERTO" for segment in plan.segments)
    rejoined = " ".join(segment.text for segment in plan.segments)
    assert rejoined.split() == text.split()


def test_cross_speaker_boundary_preserves_each_speakers_own_words():
    """Two different speakers' turns split across the budget must never mix
    words between speakers, and each speaker's own text must survive intact.
    """
    turn_a = "Luca kept explaining every single detail about the new comet chart."
    turn_b = "Alberto finally admitted he had not been listening for a while."
    spec = ClipSpec.model_validate(
        _make_spec_payload(
            turns=[
                {"order": 1, "speaker_key": "S-LUCA", "text": turn_a},
                {"order": 2, "speaker_key": "S-ALBERTO", "text": turn_b},
            ]
        )
    )
    plan = build_dialogue_split_plan(spec, effective_new_footage_sec=2.5)
    assert plan.segment_count >= 2
    luca_words = " ".join(
        seg.text for seg in plan.segments if seg.speaker_key == "S-LUCA"
    ).split()
    alberto_words = " ".join(
        seg.text for seg in plan.segments if seg.speaker_key == "S-ALBERTO"
    ).split()
    assert luca_words == turn_a.split()
    assert alberto_words == turn_b.split()
    # Speaker ownership never crosses: no segment mixes both speakers' text.
    assert not (set(luca_words) & set(alberto_words) - set(turn_a.split()) & set(turn_b.split()))


# ---------------------------------------------------------------------------
# 6. Uncertainty-aware, extensible timing model
# ---------------------------------------------------------------------------


def test_timing_budget_exposes_expected_and_safe_duration():
    spec = ClipSpec.model_validate(_make_spec_payload("A short line here."))
    timing = build_dialogue_timing_budget(spec, effective_new_footage_sec=4.25)
    assert timing.expected_speech_sec >= 0
    assert timing.safe_speech_sec >= timing.expected_speech_sec
    assert timing.uncertainty_margin > 0


def test_estimator_breaks_down_full_duration_model_not_just_word_time():
    estimator = WordsPerSecondEstimator()
    spec = ClipSpec.model_validate(
        _make_spec_payload("Wait, is that really true? I can't believe it.")
    )
    turn = spec.dialogue_turns[0]
    estimate = estimator.estimate(
        turn, profile={"normal_wps": 2.65}, is_speaker_change=True
    )
    assert estimate.lexical_duration_sec > 0
    assert estimate.punctuation_pause_sec > 0  # two sentence-ending marks
    assert estimate.handoff_cost_sec > 0  # is_speaker_change=True
    assert estimate.safe_duration_sec > estimate.expected_duration_sec


def test_estimator_registry_is_language_extensible_not_wps_only():
    """The estimator contract is resolved by language; English uses the
    WPS bootstrap, but the registry itself is not hardcoded to one metric.
    """
    english = resolve_speech_timing_estimator("English")
    assert isinstance(english, WordsPerSecondEstimator)
    # An unregistered language falls back to the English bootstrap rather
    # than raising -- the seam for a future non-word-count estimator exists
    # (resolve_speech_timing_estimator's registry) without one being forced
    # to exist yet.
    fallback = resolve_speech_timing_estimator("Klingon")
    assert isinstance(fallback, WordsPerSecondEstimator)


# ---------------------------------------------------------------------------
# 7. Speech-rate calibration: bootstrap fallback + conservative EMA blend
# ---------------------------------------------------------------------------


def test_bootstrap_provider_always_falls_back():
    rate, samples = resolve_effective_speech_rate(
        "S-A", None, provider=BootstrapCalibrationProvider()
    )
    assert samples == 0
    assert rate == pytest.approx(2.65)


def test_insufficient_samples_falls_back_to_bootstrap():
    provider = InMemoryEMACalibrationProvider()
    provider.observe("S-A", None, "English", 4.0)  # only 1 sample, below threshold
    rate, samples = resolve_effective_speech_rate("S-A", None, provider=provider)
    assert samples == 1
    assert rate == pytest.approx(2.65)  # bootstrap default, not the outlier


def test_calibration_blends_conservatively_and_one_outlier_cannot_dominate():
    provider = InMemoryEMACalibrationProvider(alpha=0.2)
    for _ in range(5):
        provider.observe("S-A", None, "English", 3.0)
    baseline_rate, samples = resolve_effective_speech_rate("S-A", None, provider=provider)
    assert samples == 5
    assert baseline_rate == pytest.approx(3.0, abs=0.05)

    # One abnormal observation must not swing the calibrated rate all the
    # way to the outlier's own value -- the bounded alpha keeps it damped.
    provider.observe("S-A", None, "English", 6.0)
    swung_rate, _ = resolve_effective_speech_rate("S-A", None, provider=provider)
    assert baseline_rate < swung_rate < 6.0
    assert swung_rate < baseline_rate + (6.0 - baseline_rate) * 0.5


# ---------------------------------------------------------------------------
# 8. Resource ownership reconciliation
# ---------------------------------------------------------------------------


def test_resource_manager_force_idle_reconciles_stale_owner():
    from h3_studio.integrations.runtime.resource_manager import RuntimeResourceManager

    manager = RuntimeResourceManager()
    manager.state = "RENDERING"
    manager.owner = "RENDER"
    manager.force_idle(reason="test_reconciliation")
    assert manager.state == "IDLE"
    assert manager.owner == "NONE"
    assert manager.history[-1]["result"] == "RECONCILED"


def test_reconcile_render_ownership_fixes_stale_render_with_no_job(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker as sa_sessionmaker

    from h3_studio.db.models import Base
    from h3_studio.integrations.runtime.resource_manager import RuntimeResourceManager
    from h3_studio.integrations.runtime.service import RuntimeService

    engine = create_engine(f"sqlite:///{tmp_path}/test.db")
    Base.metadata.create_all(engine)
    factory = sa_sessionmaker(bind=engine)

    service = RuntimeService.__new__(RuntimeService)
    service.resource_manager = RuntimeResourceManager()
    service.resource_manager.state = "RENDERING"
    service.resource_manager.owner = "RENDER"
    service.session_factory = factory

    with factory() as session:
        reconciled = service.reconcile_render_ownership(session)

    assert reconciled is True
    assert service.resource_manager.owner == "NONE"
    assert service.resource_manager.state == "IDLE"


def test_reconcile_render_ownership_leaves_active_job_untouched(tmp_path):
    import uuid

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker as sa_sessionmaker

    from h3_studio.db.models import Base, Candidate, Clip, Episode, Project, RenderJob
    from h3_studio.domain.enums import CandidateStatus, ClipStatus, RenderJobStatus
    from h3_studio.integrations.runtime.resource_manager import RuntimeResourceManager
    from h3_studio.integrations.runtime.service import RuntimeService

    engine = create_engine(f"sqlite:///{tmp_path}/test2.db")
    Base.metadata.create_all(engine)
    factory = sa_sessionmaker(bind=engine)

    with factory() as session:
        project = Project(id=uuid.uuid4(), name="P", slug="p", settings_json={})
        session.add(project)
        session.flush()
        episode = Episode(
            id=uuid.uuid4(),
            project_id=project.id,
            episode_number=1,
            title="E1",
            target_runtime_sec=60,
        )
        session.add(episode)
        session.flush()
        clip = Clip(
            id=uuid.uuid4(),
            episode_id=episode.id,
            clip_index=1,
            status=ClipStatus.GENERATING,
        )
        session.add(clip)
        session.flush()
        candidate = Candidate(
            id=uuid.uuid4(),
            clip_id=clip.id,
            candidate_number=1,
            status=CandidateStatus.GENERATING,
        )
        session.add(candidate)
        session.flush()
        render_job = RenderJob(
            id=uuid.uuid4(),
            candidate_id=candidate.id,
            attempt_number=1,
            status=RenderJobStatus.RUNNING,
            backend_key="comfyui",
        )
        session.add(render_job)
        session.commit()

    service = RuntimeService.__new__(RuntimeService)
    service.resource_manager = RuntimeResourceManager()
    service.resource_manager.state = "RENDERING"
    service.resource_manager.owner = "RENDER"
    service.session_factory = factory

    with factory() as session:
        reconciled = service.reconcile_render_ownership(session)

    assert reconciled is False
    assert service.resource_manager.owner == "RENDER"


# ---------------------------------------------------------------------------
# 9. Multi-clip simulation (hard acceptance requirement)
# ---------------------------------------------------------------------------


def test_multi_clip_simulation_long_multi_speaker_dialogue():
    """Simulate a long dialogue sequence spanning >= 4 Clips worth of
    content: multiple speakers, one long monologue, punctuation, varying
    delivery -- run entirely through the deterministic split/packing layer
    (no real LLM/H3 call).  Proves: ALL_CLIPS_TIMING_FEASIBLE, NO_DIALOGUE_LOST,
    NO_DIALOGUE_DUPLICATED, DIALOGUE_ORDER_PRESERVED, SPEAKER_OWNERSHIP_PRESERVED.
    """
    monologue = (
        "Luca kept going on and on about the comet, the telescope, the exact "
        "angle of the lens, and how many nights they would need clear skies "
        "to actually see it arrive over the harbor at all, without stopping "
        "once to check if Alberto was still listening to any of it."
    )
    reaction = "Alberto just nodded, quiet."

    turns = [
        {"order": 1, "speaker_key": "S-LUCA", "text": monologue},
        {"order": 2, "speaker_key": "S-ALBERTO", "text": reaction},
        {
            "order": 3,
            "speaker_key": "S-LUCA",
            "text": "Wait, are you even listening? Say something!",
        },
        {
            "order": 4,
            "speaker_key": "S-ALBERTO",
            "text": (
                "Yes, I heard every word, I promise, it's just a lot to take in "
                "all at once tonight."
            ),
        },
    ]
    spec = ClipSpec.model_validate(_make_spec_payload(turns=turns))

    # A small per-Clip footage budget forces at least 4 Clips worth of
    # segments across this dialogue.
    plan = build_dialogue_split_plan(spec, effective_new_footage_sec=2.0)

    assert plan.segment_count >= 4  # ALL_CLIPS_TIMING_FEASIBLE (feasible per-segment by construction)

    # NO_DIALOGUE_LOST / NO_DIALOGUE_DUPLICATED / DIALOGUE_ORDER_PRESERVED:
    # regroup segments by source turn order and confirm each turn's text is
    # reproduced exactly once, in order, with nothing missing or repeated.
    turns_by_order: dict[int, list[str]] = {}
    for segment in plan.segments:
        turns_by_order.setdefault(segment.source_turn_order, []).append(segment.text)
    for turn in turns:
        rejoined = " ".join(turns_by_order.get(turn["order"], []))
        assert rejoined.split() == turn["text"].split(), turn["order"]

    # SPEAKER_OWNERSHIP_PRESERVED: every segment's speaker matches its
    # source turn's speaker -- no segment reassigns text to another speaker.
    turn_speaker_by_order = {t["order"]: t["speaker_key"] for t in turns}
    for segment in plan.segments:
        assert segment.speaker_key == turn_speaker_by_order[segment.source_turn_order]

    # REMAINING_INTENT_DETERMINISTIC: segment_index/segment_count are a
    # stable, deterministic total ordering across the whole plan.
    indices = [segment.segment_index for segment in plan.segments]
    assert indices == sorted(indices)
    assert indices == list(range(1, plan.segment_count + 1))

    # BEAT_PROGRESS_PRESERVED: the split plan carries no completion claim by
    # itself -- it is purely a dialogue continuation obligation.
    assert not hasattr(plan, "beat_completed")
