"""F15-D regression coverage for compact, model-facing creative contracts."""

from h3_studio.planning.system_prompts import CLIP_SPEC_SYSTEM_PROMPT, REPAIR_SYSTEM_PROMPT


def test_clip_prompt_explains_director_and_audio_bounds() -> None:
    assert "start_framing and\nend_framing must each stay comfortably below 500" in CLIP_SPEC_SYSTEM_PROMPT
    assert "never write dialogue labels or summaries" in CLIP_SPEC_SYSTEM_PROMPT
    assert "intentional_vocal_events must both be empty" in CLIP_SPEC_SYSTEM_PROMPT


def test_repair_prompt_explains_compaction_and_dialogue_authority() -> None:
    assert "shorten those fields rather\nthan copying long continuity text" in REPAIR_SYSTEM_PROMPT
    assert "Move every spoken word into dialogue_turns" in REPAIR_SYSTEM_PROMPT
