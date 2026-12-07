"""P12.13 CPU tests: adaptive duration model, calibration hygiene, adaptive D2 packing."""

from __future__ import annotations

import pytest

from h3_studio.production.adaptive_speech_timing import (
    AdaptiveSpeechDurationModel,
    VoicePaceConfig,
)
from h3_studio.production.dialogue_arc import (
    DialogueArcTurn,
    build_dialogue_arc_plan,
    plan_dialogue_arc_segments,
)
from h3_studio.production.speech_pace_calibration import (
    MIN_TRUSTED_SAMPLES,
    SpeechObservation,
    SpeechPaceCalibrationStore,
    WordTiming,
)

START, CONT = 5.167, 4.250


def _turn(order: int, speaker: str, text: str) -> DialogueArcTurn:
    return DialogueArcTurn(order=order, speaker_key=speaker, text=text)


def _words(text: str, start: float, rate: float) -> list[WordTiming]:
    out, t = [], start
    for w in text.split():
        out.append(WordTiming(w, t, t + 1 / rate * 0.9))
        t += 1 / rate
    return out


def _obs(i: int, **kw) -> SpeechObservation:
    text = "we should leave before the storm reaches the harbor"
    base = dict(source_id=f"s{i}", speaker_key="A", delivery="NORMAL", language="English", expected_text=text,
                actual_transcript=text, words=_words(text, 0.3, 2.6), clip_new_footage_sec=START, asr_confidence=0.95,
                voice_identity_verified=True, candidate_status="APPROVED")
    base.update(kw)
    return SpeechObservation(**base)


def _flat(segments):
    return [(t.speaker_key, t.text) for s in segments for t in s.turns]


LONG = " ".join(f"w{i}" for i in range(48))[:230].rsplit(" ", 1)[0]


def test_default_path_unchanged_without_model():
    turns = (_turn(1, "A", "hello there friend"), _turn(2, "B", "good to see you again"))
    segs = plan_dialogue_arc_segments(turns, must_complete_points=(), optional_points=(), effective_new_footage_sec=START)
    assert len(segs) == 1 and segs[0].is_final


def test_adaptive_long_line_spans_clips_without_text_loss():
    model = AdaptiveSpeechDurationModel()
    turns = (_turn(1, "A", LONG),)
    segs = plan_dialogue_arc_segments(turns, must_complete_points=(), optional_points=(), effective_new_footage_sec=START,
                                      duration_model=model, footage_schedule=[START, CONT, CONT, CONT, CONT])
    assert len(segs) >= 2
    assert " ".join(t.text for s in segs for t in s.turns) == LONG
    assert sum(s.is_final for s in segs) == 1 and segs[-1].is_final
    assert {s.segment_count for s in segs} == {len(segs)}


def test_fast_fits_more_than_slow():
    text = " ".join(["alpha"] * 14)
    fast = plan_dialogue_arc_segments((_turn(1, "A", text),), must_complete_points=(), optional_points=(), effective_new_footage_sec=CONT,
                                      duration_model=AdaptiveSpeechDurationModel(), turn_delivery={1: "FAST"})
    slow = plan_dialogue_arc_segments((_turn(1, "A", text),), must_complete_points=(), optional_points=(), effective_new_footage_sec=CONT,
                                      duration_model=AdaptiveSpeechDurationModel(), turn_delivery={1: "SLOW"})
    assert len(slow) >= len(fast)


def test_cjk_split_is_lossless():
    text = "我們必須在暴風雨抵達港口之前離開這裡因為再不走就來不及了你聽見外面的聲音了嗎"
    segs = plan_dialogue_arc_segments((_turn(1, "A", text),), must_complete_points=(), optional_points=(), effective_new_footage_sec=CONT,
                                      duration_model=AdaptiveSpeechDurationModel(language="Chinese"), language="Chinese")
    assert "".join(t.text for s in segs for t in s.turns).replace(" ", "") == text


def test_abab_alternation_preserves_order_and_speakers():
    turns = tuple(_turn(i + 1, "AB"[i % 2], f"line number {i} goes right here") for i in range(8))
    segs = plan_dialogue_arc_segments(turns, must_complete_points=(), optional_points=(), effective_new_footage_sec=START,
                                      duration_model=AdaptiveSpeechDurationModel(), footage_schedule=[START] + [CONT] * 9)
    assert _flat(segs) == [(t.speaker_key, t.text) for t in turns]
    assert len(segs) >= 2


def test_plan_builds_and_validates():
    turns = (_turn(1, "A", LONG), _turn(2, "B", "I heard every word of that"))
    plan = build_dialogue_arc_plan(continuation_id="c1", participants=("A", "B"), turns=turns, effective_new_footage_sec=START,
                                   duration_model=AdaptiveSpeechDurationModel(), footage_schedule=[START] + [CONT] * 8)
    assert plan.segments[-1].is_final and len(plan.segments) >= 2


def test_calibration_needs_min_samples_and_rejects_pollution():
    store = SpeechPaceCalibrationStore()
    for i in range(MIN_TRUSTED_SAMPLES - 1):
        assert store.observe(_obs(i)).accepted
    assert store.resolve_rate("A", "NORMAL", "English") is None
    bad = [
        _obs(100, asr_confidence=0.4),
        _obs(101, voice_identity_verified=False),
        _obs(102, candidate_status="REJECTED"),
        _obs(103, actual_transcript="we should leave before"),
        _obs(104, qc_flags=frozenset({"SPEAKER_SWAP"})),
    ]
    for o in bad:
        assert not store.observe(o).accepted
    assert store.sample_count("A", "NORMAL", "English") == MIN_TRUSTED_SAMPLES - 1
    assert store.observe(_obs(MIN_TRUSTED_SAMPLES)).accepted
    assert store.resolve_rate("A", "NORMAL", "English") is not None
    assert not store.observe(_obs(0)).accepted  # idempotent
    assert len(store.report()["rejected_by_reason"]) >= 4


def test_calibration_rollback_and_persistence(tmp_path):
    p = tmp_path / "cal.json"
    store = SpeechPaceCalibrationStore(p)
    for i in range(6):
        store.observe(_obs(i))
    store.rollback(3, "test")
    assert SpeechPaceCalibrationStore(p).store_version == 3


def test_calibrated_model_is_p90_conservative():
    store = SpeechPaceCalibrationStore()
    for i in range(8):
        store.observe(_obs(i, words=_words("we should leave before the storm reaches the harbor", 0.3, 2.2 + 0.1 * i)))
    cal = AdaptiveSpeechDurationModel(calibration=store).estimate_text("we should leave before the storm", "A")
    boot = AdaptiveSpeechDurationModel().estimate_text("we should leave before the storm", "A")
    assert cal.safe_duration_sec >= cal.expected_duration_sec
    assert boot.safe_duration_sec >= boot.expected_duration_sec


def test_voice_config_validates():
    with pytest.raises(Exception):
        VoicePaceConfig.model_validate({"profiles": {"A": {"baseline_scale": 99}}})
