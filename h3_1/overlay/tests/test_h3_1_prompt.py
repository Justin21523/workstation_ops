"""H3-1 (patch h3_1_prompt): pm-v2 Execution timeline without the lead-in span, FAST_URGENT prose shortened.

Fixtures are the real ClipSpecs of EP7 clip1 (the garbled-dialogue clip, FAST_URGENT), EP5 clip1 (SLOW) and EP1 clips
(approved, no typed intent) with the prompt text the compiler produced BEFORE the patch."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.schemas import ClipSpec

FIX = json.loads((Path(__file__).parent / "fixtures" / "h3_1_prompt_clips.json").read_text())
TIMELINE_LINE = re.compile(r"^\d+\.\d+s-\d+\.\d+s: ")


def _compile(key: str) -> str:
    item = FIX[key]
    spec = ClipSpec.model_validate(item["clip_spec"])
    return project_h3_execution_prompt(
        spec,
        speaker_audio_tags=item["speaker_audio_tags"],
        sampled_duration_sec=item["effective_new_footage_sec"],
        effective_new_footage_sec=item["effective_new_footage_sec"],
        prompt_profile="H3_OFFICIAL_NATIVE_REF2VA_V2",
    ).text


def _timeline(text: str) -> list[str]:
    return [line for line in text.splitlines() if TIMELINE_LINE.match(line)]


def _without_timeline(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not TIMELINE_LINE.match(line))


def test_ep7_fast_urgent_has_no_lead_in_and_speech_starts_at_0_20() -> None:
    text = _compile("ep7_c1")
    assert "lead-in" not in text.lower()
    lines = _timeline(text)
    assert lines[0].startswith("0.00s-0.20s: Establishing physical beat")
    assert lines[1].startswith("0.20s-") and "says: <d>[English] I finally saw it myself.</d>" in lines[1]
    assert "(delivery: brisk, urgent pace)" in lines[1]
    assert "single line" not in lines[1] and "stopping at once" not in text
    assert lines[-1].endswith("NO additional intelligible dialogue occurs.")          # P3: the closing clause is untouched
    assert FIX["ep7_c1"]["before_text"].count("Continued physical lead-in") == 1      # the fixture really is the pre-patch output


def test_ep7_dialogue_window_uses_safe_duration() -> None:
    lines = _timeline(_compile("ep7_c1"))
    start, end = (float(x) for x in re.match(r"^(\d+\.\d+)s-(\d+\.\d+)s", lines[1]).groups())
    assert start == 0.20 and 2.3 <= end - start <= 2.4          # adaptive safe_duration_sec of this FAST line is 2.34 s


@pytest.mark.parametrize("key", ["ep5_c1", "ep1_c2", "ep1_c10"])
def test_other_clips_only_differ_in_the_timeline(key: str) -> None:
    before, after = FIX[key]["before_text"], _compile(key)
    assert _without_timeline(after) == _without_timeline(before)
    assert "lead-in" not in after.lower()
    assert [l.split(": ", 1)[1].split(" says:")[0] for l in _timeline(after) if " says: " in l] == \
           [l.split(": ", 1)[1].split(" says:")[0] for l in _timeline(before) if " says: " in l]    # same delivery/speaker text


def test_slow_and_natural_prose_unchanged() -> None:
    from h3_studio.domain.enums import SpeechDeliveryIntent
    from h3_studio.production.speech_delivery import delivery_intent_prose

    assert delivery_intent_prose(SpeechDeliveryIntent.SLOW_DELIBERATE) == "speaking slowly and deliberately"
    assert delivery_intent_prose(SpeechDeliveryIntent.NATURAL) == "speaking at a natural pace"
