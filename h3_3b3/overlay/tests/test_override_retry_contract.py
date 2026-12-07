import pytest
from pydantic import ValidationError

from h3_studio.api.routes.overrides import CandidateOverrideRequest
from h3_studio.domain.enums import RetryAction


def test_speaker_fix_is_only_audio_context_change() -> None:
    payload = CandidateOverrideRequest(
        retry_action=RetryAction.SPEAKER_FIX_5CTX,
        audio_context=5,
    )

    assert payload.retry_action is RetryAction.SPEAKER_FIX_5CTX


def test_speaker_fix_rejects_prompt_or_seed_changes() -> None:
    with pytest.raises(ValidationError, match="only changes audio context"):
        CandidateOverrideRequest(
            retry_action=RetryAction.SPEAKER_FIX_5CTX,
            audio_context=5,
            overrides={"camera": "new camera"},
        )


def test_reroll_must_use_dedicated_endpoint() -> None:
    with pytest.raises(ValidationError, match="dedicated reroll action"):
        CandidateOverrideRequest(retry_action=RetryAction.REROLL, seed=42)


def test_rewrite_requires_a_creative_override() -> None:
    with pytest.raises(ValidationError, match="at least one semantic"):
        CandidateOverrideRequest(retry_action=RetryAction.REWRITE)
