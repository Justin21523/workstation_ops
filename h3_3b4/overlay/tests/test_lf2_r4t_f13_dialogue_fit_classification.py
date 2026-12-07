"""LF2-R4T-F13: real root cause of a live Clip 6 truncation failure.

The old ``dialogue_fit_only`` classification fired whenever
``DIALOGUE_DURATION_OVER_BUDGET`` appeared *anywhere* in the critique text,
even alongside unrelated blocking issues (a temporal leak, a missing event
realization). That produced a repair request scope-restricted to "dialogue
wording only" while implicitly still needing to fix the unrelated fields
the restriction forbade touching -- an impossible task under the smaller
1024-token dialogue-fit budget. Real evidence:
docs/production_runs/lf2_r4t_f12_live_luca/clip_6_ATTEMPT1_truncation.json
(finish_reason="length", completion_tokens=1024, three simultaneous
blocking stages: INTRA_CLIP_TEMPORAL, STORY_PROGRESSION, TIMING_DENSITY).
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from h3_studio.planning.schemas import ClipSpec
from h3_studio.planning.service import (
    _is_dialogue_fit_only_critique,
    _only_timing_density_blocking,
    _timing_density_blocking_eligible_for_split,
)
from h3_studio.production.candidate_generation import _base_clip_spec_payload
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.speech_contract import build_dialogue_split_plan


def test_pure_dialogue_timing_issue_is_dialogue_fit_only() -> None:
    critique = {
        "issues": [
            {"severity": "CRITICAL", "stage": "TIMING_DENSITY", "path": "ClipSpec", "message": "DIALOGUE_DURATION_OVER_BUDGET"},
        ]
    }
    assert _is_dialogue_fit_only_critique(critique) is True


def test_dialogue_timing_plus_unrelated_blocking_issue_is_not_dialogue_fit_only() -> None:
    """The exact real Clip 6 shape: TIMING_DENSITY co-occurring with
    INTRA_CLIP_TEMPORAL and STORY_PROGRESSION failures must fall through to
    the full-budget general repair, not the narrow 1024-token one."""
    critique = {
        "issues": [
            {"severity": "CRITICAL", "stage": "INTRA_CLIP_TEMPORAL", "path": "ClipSpec", "message": "FUTURE_TEMPORAL_CONTEXT_LEAK: moonlit, night"},
            {"severity": "CRITICAL", "stage": "STORY_PROGRESSION", "path": "ClipSpec", "message": "STORY_ALIGNMENT_NO_PROGRESS"},
            {"severity": "CRITICAL", "stage": "TIMING_DENSITY", "path": "ClipSpec", "message": "DIALOGUE_DURATION_OVER_BUDGET"},
        ]
    }
    assert _is_dialogue_fit_only_critique(critique) is False


def test_no_issues_is_not_dialogue_fit_only() -> None:
    assert _is_dialogue_fit_only_critique({"issues": []}) is False


def test_timing_density_multi_line_issues_still_count_as_only_blocking_stage() -> None:
    """Real production finding (LF2-R4T-F13, Clip 10, live Luca episode):
    TIMING_DENSITY genuinely was the only BLOCKING stage, but it emits
    several descriptive issue lines for one problem (the code, the
    estimate, a silent-tail note) -- only one of which contains the literal
    substring "DIALOGUE_DURATION_OVER_BUDGET". The split-fallback trigger
    must key off the BLOCKING stage name, not require every issue line to
    contain that substring, or it can never fire for a real TIMING_DENSITY
    failure."""
    stages = {
        "TIMING_DENSITY": {
            "status": "BLOCKING",
            "issues": [
                "DIALOGUE_DURATION_OVER_BUDGET",
                "DialogueTimingBudget: available=3.250s estimated=7.925s words=21",
                "Speaker boundary has no planned silent tail",
            ],
        },
        "SCHEMA": {"status": "PASS", "issues": []},
    }
    assert _only_timing_density_blocking(stages) is True


def test_timing_density_plus_unrelated_blocking_stage_is_not_only_blocking() -> None:
    stages = {
        "TIMING_DENSITY": {"status": "BLOCKING", "issues": ["DIALOGUE_DURATION_OVER_BUDGET"]},
        "INTRA_CLIP_TEMPORAL": {"status": "BLOCKING", "issues": ["FUTURE_TEMPORAL_CONTEXT_LEAK: night"]},
    }
    assert _only_timing_density_blocking(stages) is False


def test_no_stages_is_not_only_blocking() -> None:
    assert _only_timing_density_blocking(None) is False
    assert _only_timing_density_blocking({}) is False


# ---------------------------------------------------------------------------
# LF2-R4T-F15-G: the split-fallback gate is a superset of
# _only_timing_density_blocking -- it must also tolerate a co-occurring
# ENDING_EVIDENCE/ENDING_CONSISTENCY blocking stage (a stale full-proposal
# ending contradiction must not prevent legal segmentation of otherwise-valid
# long dialogue), but still reject any genuinely unrelated blocking stage.
# ---------------------------------------------------------------------------


def test_timing_density_alone_is_eligible_for_split() -> None:
    stages = {"TIMING_DENSITY": {"status": "BLOCKING", "issues": ["DIALOGUE_DURATION_OVER_BUDGET"]}}
    assert _timing_density_blocking_eligible_for_split(stages) is True


def test_timing_density_plus_ending_evidence_is_eligible_for_split() -> None:
    """The real production shape: a stale/contradictory full-proposal
    ending co-occurring with TIMING_DENSITY must not permanently disqualify
    legal segmentation -- the next segment gets a freshly-derived ending."""
    stages = {
        "TIMING_DENSITY": {"status": "BLOCKING", "issues": ["DIALOGUE_DURATION_OVER_BUDGET"]},
        "ENDING_EVIDENCE": {"status": "BLOCKING", "issues": ["ENDING_STATE_SPEAKER_CONTRADICTION"]},
    }
    assert _timing_density_blocking_eligible_for_split(stages) is True


def test_timing_density_plus_ending_consistency_is_eligible_for_split() -> None:
    stages = {
        "TIMING_DENSITY": {"status": "BLOCKING", "issues": ["DIALOGUE_DURATION_OVER_BUDGET"]},
        "ENDING_CONSISTENCY": {"status": "BLOCKING", "issues": ["ENDING_STATE_MOUTH_CONTRADICTION"]},
    }
    assert _timing_density_blocking_eligible_for_split(stages) is True


def test_timing_density_plus_unrelated_stage_is_not_eligible_for_split() -> None:
    """A genuinely separate defect (not resolved by fresh per-segment
    ending derivation) must still block the split fallback."""
    stages = {
        "TIMING_DENSITY": {"status": "BLOCKING", "issues": ["DIALOGUE_DURATION_OVER_BUDGET"]},
        "INTRA_CLIP_TEMPORAL": {"status": "BLOCKING", "issues": ["FUTURE_TEMPORAL_CONTEXT_LEAK: night"]},
    }
    assert _timing_density_blocking_eligible_for_split(stages) is False


def test_ending_evidence_without_timing_density_is_not_eligible_for_split() -> None:
    stages = {"ENDING_EVIDENCE": {"status": "BLOCKING", "issues": ["ENDING_STRUCTURE_INCOMPLETE"]}}
    assert _timing_density_blocking_eligible_for_split(stages) is False


def test_no_stages_is_not_eligible_for_split() -> None:
    assert _timing_density_blocking_eligible_for_split(None) is False
    assert _timing_density_blocking_eligible_for_split({}) is False


def test_split_fallback_survives_compiled_clip_spec_provenance_fields() -> None:
    """Real production finding (LF2-R4T-F13, Clip 10, live Luca episode):
    PlanningService.plan()'s dialogue-split fallback validates
    attempt.clip_spec -- the *compiled* ExecutableClipSpec, which carries
    backend compiler provenance fields (proposal_sha256,
    compiled_authority_hash, compiler_version, field_provenance) the strict
    base ClipSpec (extra="forbid") rejects. Validating it directly always
    raised pydantic.ValidationError (a ValueError), silently swallowed by
    the surrounding `except (TypeError, ValueError, KeyError): break`, so
    the split fallback could never actually succeed no matter how cleanly
    TIMING_DENSITY-only the failure was -- confirmed by direct reproduction
    against real Clip 10 evidence during this session. Project through
    _base_clip_spec_payload first, exactly as candidate_generation.py
    already does."""
    base_spec = ClipSpec(
        purpose="Alberto reacts warmly",
        story_intent="Luca keeps talking",
        style="cinematic",
        continuity="continue",
        camera="medium two-shot",
        actions="They walk and talk.",
        audio="ambience only",
        ending_state="They keep walking.",
        bindings=(
            SpeakerBinding(
                speaker_key="s1", subject_index=1, character_label="Luca",
                picture_slot_indexes=(1,), audio_slot_index=1,
            ),
        ),
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="s1", text="...and then we learned about the nebulae, it was like..."),
        ),
    )
    compiled_payload = {
        **base_spec.model_dump(mode="json"),
        "proposal_sha256": "a" * 64,
        "compiled_authority_hash": "b" * 64,
        "compiler_version": "r4t-f7-v1",
        "field_provenance": {"purpose": "BACKEND_COMPILER"},
    }

    with pytest.raises(ValidationError):
        ClipSpec.model_validate(compiled_payload)

    split_spec = ClipSpec.model_validate(_base_clip_spec_payload(compiled_payload))
    plan = build_dialogue_split_plan(split_spec, effective_new_footage_sec=4.25)
    assert len(plan.segments) > 1
