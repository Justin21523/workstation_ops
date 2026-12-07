"""P12.14: the production timing gate must not false-PASS non-space-delimited text."""

from __future__ import annotations

from types import SimpleNamespace as N

import pytest

from h3_studio.production.adaptive_speech_timing import AdaptiveSpeechDurationModel
from h3_studio.production.speech_contract import build_dialogue_timing_budget, classify_turn_script

CONT = 102 / 24
START = 124 / 24
ZH48 = "我們必須在暴風雨抵達港口之前離開這裡因為再不走就來不及了你聽見外面的聲音了嗎快走吧我們沒有時間了"
JA = "嵐が港に着く前にここを離れなければならない、外の音が聞こえるか、急いで、もう時間がないんだ"
TH = "เราต้องออกไปก่อนที่พายุจะมาถึงท่าเรือ"


def _spec(*turns, movement="STATIC", head=0.0, tail=0.0):
    ts = [N(order=i, speaker_key=sp, text=tx, delivery=[], speech_rate=rate, delivery_intent=None, pause_after_sec=0.0) for i, (sp, tx, rate) in enumerate(turns, 1)]
    return N(dialogue_turns=ts, silent_head_seconds=head, silent_tail_seconds=tail, shot_intent=N(camera_movement=movement))


def _b(*turns, footage=CONT, **kw):
    return build_dialogue_timing_budget(_spec(*turns, **{k: v for k, v in kw.items() if k in {"movement", "head", "tail"}}), effective_new_footage_sec=footage,
                                        **{k: v for k, v in kw.items() if k not in {"movement", "head", "tail"}})


def test_48_char_chinese_sentence_no_longer_false_passes():
    assert len(ZH48) >= 48
    b = _b(("a", ZH48, None))
    assert b.status == "BLOCK" and b.split_required and b.margin_sec < 0
    assert b.per_turn_estimates[0]["script_kind"] == "CJK" and b.per_turn_estimates[0]["word_count"] > 30


def test_japanese_long_sentence_blocks_without_any_language_argument():
    assert _b(("a", JA, None)).status == "BLOCK"


def test_short_cjk_line_passes_and_is_not_over_counted():
    b = _b(("a", "快走！", None))
    assert b.status in {"PASS", "WARNING"} and b.margin_sec > 0


def test_mixed_chinese_english_counts_both_parts():
    mixed = "我們 need to leave before the storm hits the harbor 快點走吧"
    b = _b(("a", mixed, None))
    est = b.per_turn_estimates[0]
    assert est["script_kind"] == "CJK" and est["cjk_units"] == 6 and est["latin_words"] >= 8
    assert est["estimated_sec"] > 3.0
    assert b.status == "BLOCK"


def test_unsupported_unspaced_script_fails_closed_never_english_default():
    b = _b(("a", TH, None))
    assert b.status == "BLOCK" and "SPEECH_DURATION_UNESTIMATABLE_UNSPACED_SCRIPT" in b.codes
    assert b.per_turn_estimates[0]["unestimatable"] is True and classify_turn_script(TH) == "UNSUPPORTED_UNSPACED"


def test_english_path_is_byte_identical_to_legacy_arithmetic():
    b = _b(("a", "We should leave before the storm reaches the harbor", None), ("b", "Understood.", None))
    assert b.per_turn_estimates[0]["script_kind"] == "SPACED" if "script_kind" in b.per_turn_estimates[0] else True
    assert b.per_turn_estimates[0]["word_count"] == 9 and b.per_turn_estimates[0]["estimated_sec"] == pytest.approx(9 / 2.65, abs=1e-6)
    assert b.speaker_handoff_count == 1


def test_start_budget_is_larger_than_continue_for_same_text():
    t = "我們必須在暴風雨抵達之前離開這裡快走吧"
    assert _b(("a", t, None), footage=START).available_speech_sec > _b(("a", t, None), footage=CONT).available_speech_sec


def test_silent_clip_and_empty_dialogue_are_not_blocked():
    b = build_dialogue_timing_budget(_spec(), effective_new_footage_sec=CONT)
    assert b.status == "PASS" and b.estimated_speech_sec == 0


def test_multi_speaker_cjk_handoff_is_deducted_once_in_available_only():
    one = _b(("a", "快走吧我們沒有時間了", None))
    two = _b(("a", "快走吧", None), ("b", "我們沒有時間了", None))
    assert two.speaker_handoff_count == 1 and two.available_speech_sec == pytest.approx(one.available_speech_sec - 0.6, abs=1e-6)
    assert two.estimated_speech_sec == pytest.approx(one.estimated_speech_sec, abs=0.05)   # no handoff cost added to the hard total


def test_optional_adaptive_model_only_informs_expected_and_safe_not_the_hard_total():
    plain = _b(("a", ZH48, None))
    withm = _b(("a", ZH48, None), adaptive_duration_model=AdaptiveSpeechDurationModel())
    assert withm.estimated_speech_sec == plain.estimated_speech_sec and withm.status == plain.status == "BLOCK"
    assert withm.safe_speech_sec >= withm.expected_speech_sec >= withm.estimated_speech_sec - 1e-6


def test_fast_is_not_assumed_to_rescue_a_long_cjk_line():
    from h3_studio.domain.enums import SpeechRate

    assert _b(("a", ZH48, SpeechRate.FAST)).status == "BLOCK"


def test_adaptive_director_cjk_segments_pass_the_fixed_gate():
    from h3_studio.planning.creative_dialogue_director import CreativeDialogueProposal, compile_director_proposal

    prop = CreativeDialogueProposal.model_validate({"participants": ["a", "b"], "turns": [{"speaker_key": "a", "text": ZH48}, {"speaker_key": "b", "text": "好，我們走。"}]})
    res = compile_director_proposal(prop, continuation_id="zh-gate", duration_model=AdaptiveSpeechDurationModel(), language="Chinese")
    assert res.ok, res.errors
    assert res.arc_plan.segment_count >= 3
    for seg, rec in zip(res.arc_plan.segments, res.timing_records, strict=True):
        if seg.is_silent:
            continue
        spec = _spec(*[(t.speaker_key, t.text, t.speech_rate) for t in seg.turns])
        assert build_dialogue_timing_budget(spec, effective_new_footage_sec=rec["new_footage_sec"]).status != "BLOCK", seg.segment_index
