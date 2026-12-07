"""F15-G Audio Authority -- ContinuationContextStrategy selection.

Pure unit tests (no DB): the typed strategy must represent the real
runtime mechanism (LATENT_AV_CONTINUATION / VIDEO_ONLY_AUDIO_RESET /
BLOCK), derived from the previous source's real raw-audio safety
evidence -- never a generic boolean, never Q5/Q7/project-specific.
"""

from __future__ import annotations

import pytest

from h3_studio.domain.invariants import (
    ContinuationArtifact,
    ContinuationContextStrategy,
    DomainInvariantError,
    continuation_context_strategy_to_silent_profile,
    continuation_source_requirements_for_strategy,
    select_continuation_context_strategy,
)


def test_safe_raw_audio_selects_latent_av_continuation() -> None:
    strategy = select_continuation_context_strategy(
        raw_audio_classification="NO_AUDIBLE_SPEECH_NO_SIGNAL",
        video_only_reset_supported=True,
    )
    assert strategy is ContinuationContextStrategy.LATENT_AV_CONTINUATION


@pytest.mark.parametrize(
    "unsafe_classification",
    ["RECOGNIZABLE_UNEXPECTED_SPEECH", "SPEECH_SAFETY_UNRESOLVED", "HUMAN_REVIEW_REQUIRED"],
)
def test_unsafe_or_unresolved_raw_audio_never_selects_latent_av(unsafe_classification: str) -> None:
    strategy = select_continuation_context_strategy(
        raw_audio_classification=unsafe_classification,
        video_only_reset_supported=True,
    )
    assert strategy is not ContinuationContextStrategy.LATENT_AV_CONTINUATION
    assert strategy is ContinuationContextStrategy.VIDEO_ONLY_AUDIO_RESET


@pytest.mark.parametrize(
    "unsafe_classification",
    ["RECOGNIZABLE_UNEXPECTED_SPEECH", "SPEECH_SAFETY_UNRESOLVED", "HUMAN_REVIEW_REQUIRED"],
)
def test_unsafe_source_with_no_reset_capability_blocks(unsafe_classification: str) -> None:
    strategy = select_continuation_context_strategy(
        raw_audio_classification=unsafe_classification,
        video_only_reset_supported=False,
    )
    assert strategy is ContinuationContextStrategy.BLOCK


def test_strategy_to_profile_mapping() -> None:
    assert (
        continuation_context_strategy_to_silent_profile(
            ContinuationContextStrategy.VIDEO_ONLY_AUDIO_RESET
        )
        == "SILENT_VIDEO_ONLY_CONTEXT"
    )
    assert (
        continuation_context_strategy_to_silent_profile(
            ContinuationContextStrategy.LATENT_AV_CONTINUATION
        )
        is None
    )


def test_block_strategy_has_no_profile_refuses_generation() -> None:
    with pytest.raises(DomainInvariantError, match="BLOCK"):
        continuation_context_strategy_to_silent_profile(ContinuationContextStrategy.BLOCK)


def test_requirements_for_strategy_matches_requirements_for_profile() -> None:
    latent_req = continuation_source_requirements_for_strategy(
        ContinuationContextStrategy.LATENT_AV_CONTINUATION
    )
    assert latent_req.required_artifacts == frozenset({ContinuationArtifact.LATENT})

    video_req = continuation_source_requirements_for_strategy(
        ContinuationContextStrategy.VIDEO_ONLY_AUDIO_RESET
    )
    assert video_req.required_artifacts == frozenset({ContinuationArtifact.VIDEO})


def test_requirements_for_block_strategy_raises() -> None:
    with pytest.raises(DomainInvariantError):
        continuation_source_requirements_for_strategy(ContinuationContextStrategy.BLOCK)
