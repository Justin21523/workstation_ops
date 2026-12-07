"""Unit tests for H3-3c-2 Phase 1b Step 2 (e2e polish: <=141 frames, sentence split, action dedup, fine _clean)."""

from __future__ import annotations

from h3_studio.planning.h3_prompt_v3.compiler import compile_v31
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.planning.h3_prompt_v3.turns import expand_spec
from tests.test_h3_prompt_v31 import CAST, inputs, spec


def test_expand_spec_with_5_frame_budget_keeps_every_clip_lte_141_and_avoids_comma_cuts() -> None:
    # Real E2E-2 monologue + E2E-1 17-word sentence pair
    monologue = (
        "About looking my daughter in the eye and telling her that her father is a man who provides, "
        "who stands up, who doesn't just roll over and die like everyone expects him to. "
        "We came to this country with nothing. Absolutely nothing. My hands were empty. My pockets were empty."
    )
    s = spec(
        ("s2", monologue),
        ("s1", "Luca stays calm."),
        actions="Marta turns off the radio cleanly.",
        present=["s2", "s1"],
    )
    segments = expand_spec(s, CAST, "auto", context_frames=5, max_total_frames=141)
    assert len(segments) >= 4
    for idx, seg in enumerate(segments):
        assert seg["estimated_frames"] <= 141, f"segment {idx} overflowed: {seg['estimated_frames']}"
        mode = "START" if seg["role"] == "START" or idx == 0 else "CONTINUE"
        out = compile_v31(
            seg["spec"],
            inputs(compiler="r5-v3.4", mode=mode, context_frames=0 if mode == "START" else 5),
        )
        assert not out["split_required"]
        assert out["frames"] <= 141, f"compiled segment {idx} frames={out['frames']}"
        assert check_v31(seg["spec"], out) == []

    # Trigger action only appears in segment 0; never repeated in segments 1..N
    assert "turns off the radio" in segments[0]["spec"]["actions"]
    for later in segments[1:]:
        assert "turns off the radio" not in later["spec"]["actions"]

    # Sentence-first guarantee: "We came to this country with nothing." and "Absolutely nothing." stay cleanly sentence-grouped
    texts = [t["text"] for seg in segments for t in seg["spec"]["dialogue_turns"]]
    assert not any(tx.endswith("who provides,") for tx in texts)


def test_clean_retains_physical_action_when_paired_with_speech_clause() -> None:
    s = spec(
        ("s2", "Listen carefully to what I say."),
        actions="Alberto steps closer, voice dropping to a serious tone.",
        present=["s2", "s1"],
    )
    out = compile_v31(s, inputs(compiler="r5-v3.4"))
    assert "steps closer" in out["prompt"]
    assert "voice dropping" not in out["prompt"]
    assert check_v31(s, out) == []
