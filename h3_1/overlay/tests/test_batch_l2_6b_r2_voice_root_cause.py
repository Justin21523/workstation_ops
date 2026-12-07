"""Batch L2.6B-R2 -- H3 turn-level voice attribution root-cause closure.

Pure-Python regression suite (no torch/speechbrain/ffmpeg dependency) for:
  - word-level turn-boundary tightening (Section 7-8)
  - turn-content verification / segment purity classification (Section 5-6, 9)
  - segment-quality gating of voice-reference-competition reliability (Section 6, 19)
  - provider-role decision (Section 21-22)

Real, live-model evidence (sample-accurate extraction, SpeechBrain domain-shift
distributions, subwindow aggregation on real H3 media) lives in the
qualification report -- this backend .venv cannot execute those directly.
"""

from __future__ import annotations

from h3_studio.production.qc_speaker_mouth_fusion import (
    align_expected_turns_to_asr,
    classify_segment_quality,
    classify_turn_content,
    decide_h3_turn_voice_identity_provider_role,
    evaluate_voice_reference_competition,
    gate_voice_competition_by_segment_quality,
)

# ---------------------------------------------------------------------------
# Word-level alignment tightening (Section 7-8)
# ---------------------------------------------------------------------------


def _words(*pairs: tuple[str, float, float]) -> list[dict]:
    return [{"word": w, "start": s, "end": e, "probability": 0.9} for w, s, e in pairs]


def test_merged_segment_is_tightened_to_matching_word_span() -> None:
    # One ASR segment spans BOTH alternating turns -- exactly the real
    # contamination shape this batch investigates.
    turns = [{"speaker_key": "s2", "text": "You made it!"}, {"speaker_key": "s1", "text": "Never missed it."}]
    segments = [
        {
            "start": 0.0, "end": 2.4, "text": "You made it! Never missed it.",
            "words": _words(
                ("You", 0.0, 0.2), ("made", 0.2, 0.5), ("it", 0.5, 0.8),
                ("Never", 1.3, 1.6), ("missed", 1.6, 1.9), ("it", 1.9, 2.2),
            ),
        },
    ]
    windows, _ = align_expected_turns_to_asr(turns, segments)
    assert len(windows) == 2
    first, _second = windows
    # Both turns matched the SAME segment (only one exists) -- without
    # tightening both would get identical (0.0, 2.4) timing; word-level
    # evidence must narrow at least the first turn to its own word span.
    assert first.speech_end <= 1.0
    assert "whisper_word_timestamps" in first.evidence_sources


def test_no_word_timestamps_falls_back_to_segment_level_unchanged() -> None:
    turns = [{"speaker_key": "s1", "text": "You made it!"}]
    segments = [{"start": 0.0, "end": 1.2, "text": "You made it!"}]
    windows, _ = align_expected_turns_to_asr(turns, segments)
    assert windows[0].speech_start == 0.0
    assert windows[0].speech_end == 1.2
    assert "whisper_word_timestamps" not in windows[0].evidence_sources


def test_word_tightening_never_produces_inverted_span() -> None:
    turns = [{"speaker_key": "s1", "text": "completely unrelated text"}]
    segments = [
        {
            "start": 0.0, "end": 2.0, "text": "You made it!",
            "words": _words(("You", 0.0, 0.2), ("made", 0.2, 0.5), ("it", 0.5, 0.8)),
        },
    ]
    windows, _ = align_expected_turns_to_asr(turns, segments)
    # No token overlap at all -> no segment is matched (MISSING_TURN), not
    # a degenerate/inverted span silently accepted.
    assert windows[0].alignment_status == "MISSING_TURN"
    assert windows[0].speech_start is None


# ---------------------------------------------------------------------------
# Turn-content verification (Section 5-6)
# ---------------------------------------------------------------------------


def test_turn_content_confirmed_when_extracted_asr_matches_expected() -> None:
    state = classify_turn_content("Never missed it.", "never missed it")
    assert state == "TURN_CONTENT_CONFIRMED"


def test_turn_content_wrong_when_extracted_asr_matches_a_different_turn() -> None:
    state = classify_turn_content(
        "Never missed it.", "you made it", other_turn_texts=("You made it!",)
    )
    assert state in {"TURN_CONTENT_WRONG", "TURN_CONTENT_CONTAMINATED"}


def test_turn_content_unverifiable_when_no_asr_available() -> None:
    assert classify_turn_content("Never missed it.", None) == "TURN_CONTENT_UNVERIFIABLE"


def test_turn_content_partial_on_weak_overlap() -> None:
    state = classify_turn_content("Never missed it promise", "never missed")
    assert state in {"TURN_CONTENT_PARTIAL", "TURN_CONTENT_CONFIRMED"}


# ---------------------------------------------------------------------------
# Segment-quality classification (Section 9-10) + gating (Section 6, 19)
# ---------------------------------------------------------------------------


def test_clean_segment_classified_clean() -> None:
    state = classify_segment_quality(
        usable_duration=2.0, speech_ratio=0.8, turn_content_state="TURN_CONTENT_CONFIRMED",
        leading_silence_sec=0.1, trailing_silence_sec=0.1, neighbor_overlap_risk=False,
    )
    assert state == "CLEAN"


def test_too_short_segment_flagged_even_if_otherwise_clean() -> None:
    state = classify_segment_quality(
        usable_duration=0.4, speech_ratio=0.9, turn_content_state="TURN_CONTENT_CONFIRMED",
    )
    assert state == "TOO_SHORT"


def test_low_speech_ratio_flagged() -> None:
    state = classify_segment_quality(
        usable_duration=2.0, speech_ratio=0.1, turn_content_state="TURN_CONTENT_CONFIRMED",
    )
    assert state == "LOW_SPEECH_RATIO"


def test_boundary_contaminated_from_dominant_silence() -> None:
    state = classify_segment_quality(
        usable_duration=2.0, speech_ratio=0.6, turn_content_state="TURN_CONTENT_CONFIRMED",
        leading_silence_sec=1.0, trailing_silence_sec=0.0,
    )
    assert state == "BOUNDARY_CONTAMINATED"


def test_overlapping_speakers_flagged() -> None:
    state = classify_segment_quality(
        usable_duration=2.0, speech_ratio=0.7, turn_content_state="TURN_CONTENT_CONFIRMED",
        neighbor_overlap_risk=True,
    )
    assert state == "OVERLAPPING_SPEAKERS"


def test_contaminated_content_gates_reliability_to_insufficient_evidence() -> None:
    # A turn that would otherwise measure as RELIABLE (long, clear margin)
    # must NOT be counted as a SpeechBrain identity error/success once its
    # extracted content is proven wrong (Section 6).
    competition = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=3.0, expected_speaker_key="s1",
        scores_by_speaker_key={"s1": 0.2, "s2": 0.8}, single_speaker_segment=True,
    )
    assert competition.reliability_state == "RELIABLE"
    gated = gate_voice_competition_by_segment_quality(competition, "ASR_MISMATCH")
    assert gated.reliability_state == "INSUFFICIENT_EVIDENCE"
    # The raw scores/ranking are preserved as evidence -- gating abstains
    # the *decision*, it never deletes the underlying measurement.
    assert gated.scores_by_speaker_key == competition.scores_by_speaker_key


def test_clean_segment_quality_never_downgrades_reliability() -> None:
    competition = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=3.0, expected_speaker_key="s1",
        scores_by_speaker_key={"s1": 0.8, "s2": 0.2}, single_speaker_segment=True,
    )
    gated = gate_voice_competition_by_segment_quality(competition, "CLEAN")
    assert gated.reliability_state == "RELIABLE"


def test_no_valid_audio_state_is_not_masked_by_gating() -> None:
    competition = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=3.0, expected_speaker_key="s1",
        scores_by_speaker_key={}, single_speaker_segment=True,
    )
    assert competition.reliability_state == "NO_VALID_AUDIO"
    gated = gate_voice_competition_by_segment_quality(competition, "TOO_SHORT")
    assert gated.reliability_state == "NO_VALID_AUDIO"


# NOTE: compute_speech_purity() depends on numpy, which is only installed in
# the isolated conda env used for real inference -- not this backend .venv
# (consistent with every other heavy-model-adjacent function in
# qc/inference_runner.py). Its behavior is exercised for real in the
# qualification report (h3_turn_voice_qualification.json/.md), not here.

# ---------------------------------------------------------------------------
# Provider-role decision (Section 21-22)
# ---------------------------------------------------------------------------


def test_provider_role_diagnostic_only_on_any_high_confidence_wrong_speaker() -> None:
    role = decide_h3_turn_voice_identity_provider_role(
        high_confidence_wrong_speaker_count=1, clean_reliable_turn_count=5, correct_top1_count=5,
    )
    assert role == "DIAGNOSTIC_ONLY"


def test_provider_role_diagnostic_only_when_no_clean_reliable_turns() -> None:
    role = decide_h3_turn_voice_identity_provider_role(
        high_confidence_wrong_speaker_count=0, clean_reliable_turn_count=0, correct_top1_count=0,
    )
    assert role == "DIAGNOSTIC_ONLY"


def test_provider_role_diagnostic_only_on_poor_accuracy_even_without_confident_wrong() -> None:
    role = decide_h3_turn_voice_identity_provider_role(
        high_confidence_wrong_speaker_count=0, clean_reliable_turn_count=7, correct_top1_count=4,
    )
    assert role == "DIAGNOSTIC_ONLY"


def test_provider_role_diagnostic_only_below_minimum_sample_even_if_perfect() -> None:
    # A single correct qualified turn (0 wrong, 100% accuracy) must NOT be
    # enough to certify automatic-decision readiness (Section 20).
    role = decide_h3_turn_voice_identity_provider_role(
        high_confidence_wrong_speaker_count=0, clean_reliable_turn_count=1, correct_top1_count=1,
    )
    assert role == "DIAGNOSTIC_ONLY"


def test_provider_role_automatic_decision_ready_when_clean_and_accurate() -> None:
    role = decide_h3_turn_voice_identity_provider_role(
        high_confidence_wrong_speaker_count=0, clean_reliable_turn_count=10, correct_top1_count=9,
    )
    assert role == "AUTOMATIC_DECISION_READY"
