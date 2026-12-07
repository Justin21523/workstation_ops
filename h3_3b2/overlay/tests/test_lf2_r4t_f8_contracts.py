"""F8 — Production Reliability, Audio Authority & Story-State Closure.

Generic Character A/B fixtures per Section 35; Luca/Alberto acceptance
fixtures live in the dedicated acceptance suite, not here.
"""

from __future__ import annotations

from h3_studio.db.models import Act, Beat, Episode, Project, Scene
from h3_studio.domain.enums import SilentSpeechClassification
from h3_studio.production.audio_policy import (
    SilentRetryState,
    classify_silent_speech,
    evaluate_silent_canonical_safety,
    silent_speech_qc_result,
)
from h3_studio.production.post_render_quality import speech_quality
from h3_studio.story.runtime_budget import simulate_episode_pacing
from h3_studio.story.story_state_ledger import (
    build_character_ledgers_from_ending,
    build_relationship_ledgers_from_ending,
    build_scene_temporal_ledger_from_ending,
)


def test_runtime_projection_beat_scene_act_never_double_count_start_credit() -> None:
    """F8 Section 20: only global Clip #1 uses START duration. Beat, Scene,
    and Act local pacing_range entries must all use continuation-only
    duration; the whole-episode aggregate is the sole place a START credit
    applies."""
    project = Project(name="P", slug="p")
    episode = Episode(project=project, episode_number=1, title="E", target_runtime_sec=200)
    act = Act(episode=episode, sequence_number=1, title="Act", target_runtime_sec=200)
    scene = Scene(act=act, sequence_number=1, title="Scene", target_runtime_sec=200, estimated_clip_budget=4)
    Beat(scene=scene, sequence_number=1, title="Beat", min_clip_budget=3, target_clip_budget=4, max_clip_budget=5)

    report = simulate_episode_pacing(
        episode, start_effective_duration_sec=5.0, continuation_effective_duration_sec=4.0
    )
    beat = report["acts"][0]["scenes"][0]["beats"][0]
    scene_range = report["acts"][0]["scenes"][0]["pacing_range"]
    act_range = report["acts"][0]["pacing_range"]

    # Beat: 4 * 4.0 = 16.0 (continuation-only, no +1.0 START delta).
    assert beat["target_runtime_sec"] == 16.0
    # Scene/Act target ranges must match the same continuation-only formula
    # as the Beat tier (count * continuation), not start + (count-1)*continuation.
    assert scene_range["target_runtime_sec_from_beats"] == 16.0
    assert act_range["target_runtime_sec_from_beats"] == 16.0

    # The whole-episode aggregate keeps exactly one START credit.
    assert report["projected_runtime_range_sec"]["target_from_beats"] == 17.0  # 5 + 3*4


def test_silent_speech_classification_only_recognizable_speech_blocks() -> None:
    assert classify_silent_speech("") is SilentSpeechClassification.NO_SPEECH
    assert (
        classify_silent_speech("uh")
        is SilentSpeechClassification.WHISPER_LOW_CONFIDENCE
    )
    assert (
        classify_silent_speech("Hey get out of here now")
        is SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH
    )
    result = silent_speech_qc_result("Hey get out of here now")
    assert result["status"] == "BLOCKING"
    assert result["code"] == "UNEXPECTED_SPEECH_DETECTED"


def test_post_render_speech_quality_uses_audio_policy_for_silent_clips() -> None:
    result = speech_quality(
        expected_text="",
        observed_transcript="Hey get out of here now",
        silent=True,
    )
    assert result["status"] == "BLOCKING"
    assert result["classification"] == "RECOGNIZABLE_UNEXPECTED_SPEECH"


def test_canonical_safety_blocks_without_override_or_safe_profile() -> None:
    decision = evaluate_silent_canonical_safety(
        speech_classification=SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH,
        silent_safe_profile_available=False,
        human_override=False,
    )
    assert decision.safe is False
    assert decision.blocking_code == "SILENT_CANONICAL_SAFETY_BLOCKED"

    overridden = evaluate_silent_canonical_safety(
        speech_classification=SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH,
        silent_safe_profile_available=False,
        human_override=True,
    )
    assert overridden.safe is True


def test_canonical_safety_video_only_reset_restricted_approval() -> None:
    """F15-G2 Q7 resumption: an available VIDEO_ONLY_AUDIO_RESET mechanism
    allows a *restricted* approval -- distinct from the never-implemented
    silent_safe_profile and from human_override -- and must never silently
    mark the source as fully UNRESTRICTED."""
    decision = evaluate_silent_canonical_safety(
        speech_classification=SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH,
        silent_safe_profile_available=False,
        human_override=False,
        video_only_reset_supported=True,
    )
    assert decision.safe is True
    assert decision.raw_audio_continuation_authority == "FORBIDDEN"
    assert decision.required_continuation_context_strategy == "VIDEO_ONLY_AUDIO_RESET"

    unrestricted = evaluate_silent_canonical_safety(
        speech_classification=SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH,
        silent_safe_profile_available=False,
        human_override=False,
        video_only_reset_supported=False,
    )
    assert unrestricted.safe is False
    assert unrestricted.raw_audio_continuation_authority == "UNRESTRICTED"


def test_canonical_safety_restricts_whisper_low_confidence_warning() -> None:
    """F15-G2 Q7/Q8: a WARNING-status WHISPER_LOW_CONFIDENCE transcript
    (suspicious, human/retry-review recommended per
    ``silent_speech_qc_result``) must not silently pass as an unrestricted
    continuation source -- it is unresolved evidence, not proof of clean
    audio, and must go through the same restricted-approval path as
    RECOGNIZABLE_UNEXPECTED_SPEECH."""
    decision = evaluate_silent_canonical_safety(
        speech_classification=SilentSpeechClassification.WHISPER_LOW_CONFIDENCE,
        qc_status="WARNING",
        silent_safe_profile_available=False,
        human_override=False,
        video_only_reset_supported=True,
    )
    assert decision.safe is True
    assert decision.raw_audio_continuation_authority == "FORBIDDEN"
    assert decision.required_continuation_context_strategy == "VIDEO_ONLY_AUDIO_RESET"

    blocked = evaluate_silent_canonical_safety(
        speech_classification=SilentSpeechClassification.WHISPER_LOW_CONFIDENCE,
        qc_status="WARNING",
        silent_safe_profile_available=False,
        human_override=False,
        video_only_reset_supported=False,
    )
    assert blocked.safe is False
    assert blocked.blocking_code == "SILENT_CANONICAL_SAFETY_BLOCKED"


def test_canonical_safety_whisper_low_confidence_pass_status_is_unrestricted() -> None:
    """A WHISPER_LOW_CONFIDENCE classification with a clean PASS status
    (too few recognized words to be suspicious) is genuinely benign and must
    remain unrestricted -- only the WARNING-status case is unresolved."""
    decision = evaluate_silent_canonical_safety(
        speech_classification=SilentSpeechClassification.WHISPER_LOW_CONFIDENCE,
        qc_status="PASS",
        silent_safe_profile_available=False,
        human_override=False,
    )
    assert decision.safe is True
    assert decision.raw_audio_continuation_authority == "UNRESTRICTED"


def test_silent_retry_state_bounded_never_loops_forever() -> None:
    state = SilentRetryState(attempt=1)
    first = state.next_retry_action(audio_carryover_suspected=True, speaker_fix_eligible=True)
    assert first["action"] == "SPEAKER_FIX_5CTX"
    state.record_attempt(first)

    second = state.next_retry_action(audio_carryover_suspected=True, speaker_fix_eligible=True)
    assert second["action"] == "REROLL"  # already used the fix once
    state.record_attempt(second)

    third = state.next_retry_action(audio_carryover_suspected=True, speaker_fix_eligible=True)
    assert third["action"] == "BLOCKED"
    assert third["reason"] == "SILENT_RETRY_BUDGET_EXHAUSTED"


def test_story_ledgers_generic_character_a_b_never_hardcode_names() -> None:
    ending_state = {
        "location": "harbor",
        "character_states": {
            "subject_a": {"pose": "standing", "expression": "resolute"},
            "subject_b": {"pose": "seated", "expression": "wary"},
        },
        "relationship_states": [
            {
                "entity_a": "subject_a",
                "entity_b": "subject_b",
                "closeness": "estranged",
                "trust": "fragile",
            }
        ],
        "environment_state": {"time_of_day": "dusk", "lighting_phase": "blue hour"},
    }
    characters = build_character_ledgers_from_ending(
        episode_id="ep-1",
        clip_index=3,
        candidate_id="cand-1",
        actual_ending_state=ending_state,
    )
    assert {c.entity_key for c in characters} == {"subject_a", "subject_b"}
    assert all(c.confirmation_mode == "HUMAN_CONFIRMED_RENDERED" for c in characters)

    relationships = build_relationship_ledgers_from_ending(
        episode_id="ep-1",
        clip_index=3,
        candidate_id="cand-1",
        actual_ending_state=ending_state,
    )
    assert len(relationships) == 1
    assert relationships[0].entity_a == "subject_a"
    assert relationships[0].entity_b == "subject_b"
    assert relationships[0].closeness == "estranged"

    scene_ledger = build_scene_temporal_ledger_from_ending(
        episode_id="ep-1",
        clip_index=3,
        candidate_id="cand-1",
        actual_ending_state=ending_state,
    )
    assert scene_ledger.time_of_day == "dusk"
    assert scene_ledger.location == "harbor"


def test_story_ledgers_report_legacy_evidence_unavailable_not_fabricated() -> None:
    from h3_studio.story.story_state_ledger import CharacterStateLedger

    ledger = CharacterStateLedger(
        entity_key="subject_a",
        episode_id="ep-1",
        clip_index=1,
        candidate_id="cand-1",
        legacy_evidence_unavailable=True,
    )
    assert ledger.legacy_evidence_unavailable is True
    assert ledger.pose == ""  # never fabricated
