"""LF2 H3 Production Studio -- Q5 qualification real defect regression.

Real bug found by direct human review: the original
scripts/qualify_q5_runner.py computed a real DETERMINISTIC_SILENT_DELIVERY
artifact for evidence purposes, but wrote it to a throwaway /tmp path via
a raw `apply_deterministic_silent_delivery` call instead of the real
`production/delivery_pipeline.py::apply_delivery_policy_if_needed`
service production itself calls at approval time. The delivery artifact
was therefore never persisted onto `Candidate.artifact_set_json`, so
`api/routes/review_media.py`'s "rendered" variant (already fixed in an
earlier P2.2-era milestone to prefer `delivery_video` over raw) had
nothing to prefer and any human pointed at a raw ComfyUI output path
heard the RAW H3 audio -- which this project has repeatedly, separately
confirmed can contain real audible signal/gibberish even for a strict
NO_DIALOGUE Candidate.

This test proves the fix structurally: the runner script must call the
real persisted-artifact service, never a scratch-path shortcut.
"""

from __future__ import annotations

from pathlib import Path

_RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "qualify_q5_runner.py"


def test_q5_runner_uses_real_persisted_delivery_service() -> None:
    source = _RUNNER.read_text(encoding="utf-8")

    assert "apply_delivery_policy_if_needed" in source, (
        "Q5 runner must call the real production delivery-policy service "
        "(production/delivery_pipeline.py::apply_delivery_policy_if_needed) "
        "so the delivery artifact is persisted onto "
        "Candidate.artifact_set_json, not merely computed and discarded."
    )
    assert "/tmp/q5_silence_evidence" not in source, (
        "Q5 runner must not write its delivery evidence to a throwaway "
        "/tmp scratch path -- api/routes/review_media.py's 'rendered' "
        "variant resolves the delivery artifact from "
        "Candidate.artifact_set_json, and a /tmp file a human is never "
        "pointed at defeats the whole purpose of the delivery-safety check."
    )
    assert "session.commit()" in source, (
        "the delivery-policy result must actually be committed so it is "
        "durably persisted, not left only in an in-memory session object."
    )


def test_q5_runner_labels_which_path_is_safe_to_judge_audio_on() -> None:
    source = _RUNNER.read_text(encoding="utf-8")

    assert "JUDGE_AUDIO_SAFETY_HERE" in source, (
        "the Q5 runner's final summary must unambiguously label which "
        "video path a human should judge audio safety on (the persisted "
        "delivery artifact) -- the raw ComfyUI path is forensic-only and "
        "must never be silently handed to a reviewer as 'the video'."
    )
    assert "FORENSIC_ONLY_DO_NOT_JUDGE_AUDIO" in source
