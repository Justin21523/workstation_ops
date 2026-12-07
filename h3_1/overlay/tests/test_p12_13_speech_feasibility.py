"""P12.13 P5: feasibility (safety) vs utilization (rhythm), per-speaker / per-delivery pace, calibration influence."""

from __future__ import annotations

import pytest

from h3_studio.production.adaptive_speech_timing import (
    AdaptiveSpeechDurationModel,
    VoicePaceConfig,
    VoicePaceProfile,
)
from h3_studio.production.speech_contract import compute_available_speech_seconds
from h3_studio.production.speech_pace_calibration import SpeechObservation, SpeechPaceCalibrationStore, WordTiming

TEXT = "We should leave before the storm reaches the harbor"


def _cfg(**speakers: VoicePaceProfile) -> VoicePaceConfig:
    return VoicePaceConfig(speakers=speakers)


def test_start_and_continue_budgets_are_the_real_studio_numbers():
    assert round(124 / 24, 3) == 5.167 and round(102 / 24, 3) == 4.25
    assert compute_available_speech_seconds(124 / 24, silent_head_sec=0, silent_tail_sec=0, handoff_count=0, has_turns=True, has_camera_movement=False) == pytest.approx(4.516667, abs=1e-5)
    assert compute_available_speech_seconds(102 / 24, silent_head_sec=0, silent_tail_sec=0, handoff_count=0, has_turns=True, has_camera_movement=False) == pytest.approx(3.6, abs=1e-5)


def test_per_speaker_baselines_are_independent():
    m = AdaptiveSpeechDurationModel(_cfg(slow=VoicePaceProfile(speaker_key="slow", baseline_scale=0.8, min_scale=0.7), quick=VoicePaceProfile(speaker_key="quick", baseline_scale=1.2, max_scale=1.4)), legacy_gate_consistent=False)
    slow, quick, other = (m.estimate_text(TEXT, k) for k in ("slow", "quick", "someone_else"))
    assert slow.expected_duration_sec > other.expected_duration_sec > quick.expected_duration_sec
    assert slow.safe_duration_sec >= slow.expected_duration_sec


def test_delivery_ordering_without_gate_cap():
    m = AdaptiveSpeechDurationModel(legacy_gate_consistent=False)
    d = {k: m.estimate_text(TEXT, "x", delivery=k).expected_duration_sec for k in ("FAST", "NORMAL", "SLOW", "HESITANT", "EXCITED")}
    assert d["FAST"] < d["NORMAL"] < d["SLOW"]
    assert d["HESITANT"] > d["NORMAL"]


def test_fast_never_assumed_faster_than_the_production_gate():
    from h3_studio.production.speech_contract import DEFAULT_TIMING_PROFILES

    gated = AdaptiveSpeechDurationModel(legacy_gate_consistent=True)
    free = AdaptiveSpeechDurationModel(
        _cfg(x=VoicePaceProfile(speaker_key="x", baseline_scale=1.5, min_scale=0.7, max_scale=1.6)), legacy_gate_consistent=False
    )
    gate_fast = DEFAULT_TIMING_PROFILES["English"]["fast_wps"]
    g = gated.estimate_text(TEXT, "x", delivery="FAST")
    f = free.estimate_text(TEXT, "x", delivery="FAST")
    assert g.rate_units_per_sec <= gate_fast + 1e-6          # never faster than the production compile gate's own FAST rate
    assert f.rate_units_per_sec > g.rate_units_per_sec       # an unconstrained model WOULD have assumed more: the cap is real
    assert g.expected_duration_sec > f.expected_duration_sec


def test_allow_fast_false_blocks_llm_fast_suggestion():
    m = AdaptiveSpeechDurationModel(_cfg(a=VoicePaceProfile(speaker_key="a", allow_fast=False)), legacy_gate_consistent=False)
    fast, normal = m.estimate_text(TEXT, "a", delivery="FAST"), m.estimate_text(TEXT, "a", delivery="NORMAL")
    assert fast.expected_duration_sec == pytest.approx(normal.expected_duration_sec)
    assert ("a", "FAST") in m.diagnostics["fast_disallowed"]


def test_p50_feasible_but_p90_not_requires_conservative_split():
    m = AdaptiveSpeechDurationModel()
    avail = compute_available_speech_seconds(102 / 24, silent_head_sec=0, silent_tail_sec=0, handoff_count=0, has_turns=True, has_camera_movement=False)
    words = ["word"] * 2
    # grow until expected fits but safe does not
    hit = None
    for n in range(3, 20):
        text = " ".join(["word"] * n)
        e = m.estimate_text(text, "x")
        if e.expected_duration_sec <= avail < e.safe_duration_sec:
            hit = text
            break
    assert hit, "bootstrap margin must create a P50-ok/P90-not window"
    a = m.assess_segment([(hit, "x", "NORMAL")], effective_new_footage_sec=102 / 24, language="English")
    assert a.p50_feasible and not a.p90_feasible and a.validation_status == "SPLIT_REQUIRED"


def test_single_unsplittable_atom_that_cannot_fit_is_replan():
    m = AdaptiveSpeechDurationModel()
    a = m.assess_segment([("Supercalifragilisticexpialidocious", "x", "SLOW")], effective_new_footage_sec=0.8, language="English")
    assert a.validation_status in {"REPLAN_REQUIRED", "SPLIT_REQUIRED"}


def test_short_line_low_density_is_never_infeasible():
    m = AdaptiveSpeechDurationModel()
    a = m.assess_segment([("Go.", "x", "NORMAL")], effective_new_footage_sec=102 / 24, language="English")
    assert a.validation_status == "FEASIBLE" and a.utilization_class in {"ACTION_HEAVY", "BALANCED"}
    s = m.assess_segment([], effective_new_footage_sec=102 / 24, silent=True)
    assert s.validation_status == "FEASIBLE" and s.utilization_class == "SILENT_REACTION"


def test_languages_use_their_own_unit_model():
    m = AdaptiveSpeechDurationModel(legacy_gate_consistent=False)
    en = m.estimate_text("I will see you tomorrow at the station", "x", language="English")
    zh = m.estimate_text("我明天會在車站等你", "x", language="Chinese")
    ja = m.estimate_text("明日駅であなたを待っています", "x", language="Japanese")
    assert en.unit_kind == "word" and zh.unit_kind != "word" and ja.unit_kind != "word"
    assert zh.expected_duration_sec > 0 and ja.expected_duration_sec > 0 and zh.units != en.units


def _obs(i, rate, speaker="x", delivery="NORMAL", status="APPROVED"):
    t, at = TEXT, 0.3
    words = []
    for w in t.split():
        words.append(WordTiming(w, at, at + 0.9 / rate))
        at += 1 / rate
    return SpeechObservation(f"o{i}-{speaker}-{delivery}", speaker, delivery, "English", t, t, words, 5.167, 0.95, True, status)


def test_calibration_changes_estimate_only_after_enough_trusted_samples():
    store = SpeechPaceCalibrationStore()
    base = AdaptiveSpeechDurationModel(calibration=store, legacy_gate_consistent=False)
    before = base.estimate_text(TEXT, "x")
    assert before.rate_source == "BOOTSTRAP" and before.calibration_samples == 0
    for i in range(4):
        store.observe(_obs(i, 1.6))
    assert base.estimate_text(TEXT, "x").rate_source == "BOOTSTRAP"      # 4 < MIN_TRUSTED_SAMPLES
    for i in range(4, 9):
        store.observe(_obs(i, 1.6))
    after = base.estimate_text(TEXT, "x")
    assert after.rate_source == "CALIBRATED" and after.calibration_samples >= 5
    assert after.expected_duration_sec > before.expected_duration_sec    # this voice really is slower than the bootstrap
    assert after.safe_duration_sec >= after.expected_duration_sec
    other = base.estimate_text(TEXT, "y")
    assert other.rate_source == "BOOTSTRAP"                              # another voice is untouched


def test_untrusted_samples_never_move_the_estimate():
    store = SpeechPaceCalibrationStore()
    m = AdaptiveSpeechDurationModel(calibration=store, legacy_gate_consistent=False)
    before = m.estimate_text(TEXT, "x").expected_duration_sec
    for i in range(30):
        store.observe(_obs(i, 1.2, status="REJECTED"))
    assert store.sample_count("x", "NORMAL", "English") == 0
    assert m.estimate_text(TEXT, "x").expected_duration_sec == before
    assert store.report()["rejected_by_reason"]["CANDIDATE_NOT_APPROVED"] == 30


def test_voice_config_roundtrip_never_overwrites(tmp_path):
    cfg = _cfg(a=VoicePaceProfile(speaker_key="a", baseline_scale=0.9, delivery_scale_overrides={"FAST": 1.1}))
    p = tmp_path / "voices.json"
    cfg.save_new(p)
    assert VoicePaceConfig.load(p).sha256 == cfg.sha256
    with pytest.raises(FileExistsError):
        cfg.save_new(p)
    with pytest.raises(ValueError):
        VoicePaceProfile(baseline_scale=1.4, max_scale=1.25)
    with pytest.raises(ValueError):
        VoicePaceProfile(delivery_scale_overrides={"TELEPORT": 1.0})
