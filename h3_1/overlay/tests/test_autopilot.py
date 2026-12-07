from __future__ import annotations

from types import SimpleNamespace

from h3_studio.domain.enums import CandidateStatus, RetryAction
from h3_studio.production.autopilot import AutopilotConfig, decide_candidate


def _candidate(*, components: dict[str, dict[str, object]], proposed: list[str] | None = None):
    clip = SimpleNamespace(previous_canonical_clip_id=None)
    return SimpleNamespace(
        status=CandidateStatus.REVIEW_PENDING,
        clip=clip,
        qc_review_json={
            "passed": True,
            "candidate_quality_report": {"components": components},
        },
        execution_snapshot_json={"llm_proposed_event_ids": proposed or []},
    )


def _pass_components() -> dict[str, dict[str, object]]:
    return {
        "media": {"status": "PASS"},
        "speech_adherence": {"status": "PASS"},
        "temporal": {"status": "PASS"},
        "canonical_provenance": {"status": "PASS"},
        "visual_continuity": {"status": "PASS"},
        "voice_identity": {"status": "PASS"},
        "perceptual_continuity": {"status": "PASS"},
    }


def test_autopilot_approves_only_complete_qc_but_never_confirms_llm_proposals():
    decision = decide_candidate(
        _candidate(components=_pass_components(), proposed=["event-a"]),
        AutopilotConfig(enabled=True, auto_confirm_events=True),
    )

    assert decision.action == "APPROVE"
    assert decision.confirmed_event_ids == ()


def test_autopilot_rejects_blocking_speech_evidence():
    components = _pass_components()
    components["speech_adherence"] = {"status": "BLOCKING", "code": "UNEXPECTED_SPEECH_DETECTED"}

    decision = decide_candidate(
        _candidate(components=components), AutopilotConfig(enabled=True)
    )

    assert decision.action == "REJECT"
    assert decision.reason == "UNEXPECTED_SPEECH_DETECTED"


def test_unexpected_speech_on_continue_selects_one_targeted_audio_context_retry():
    components = _pass_components()
    components["speech_adherence"] = {
        "status": "BLOCKING",
        "code": "UNEXPECTED_SPEECH_DETECTED",
    }
    candidate = _candidate(components=components)
    candidate.clip.clip_index = 2
    candidate.retry_action = None

    decision = decide_candidate(candidate, AutopilotConfig(enabled=True))

    assert decision.retry_action.value == "SPEAKER_FIX_5CTX"


def test_targeted_audio_context_retry_is_not_repeated_for_same_candidate():
    components = _pass_components()
    components["speech_adherence"] = {
        "status": "BLOCKING",
        "code": "UNEXPECTED_SPEECH_DETECTED",
    }
    candidate = _candidate(components=components)
    candidate.clip.clip_index = 2
    candidate.retry_action = RetryAction.SPEAKER_FIX_5CTX

    decision = decide_candidate(candidate, AutopilotConfig(enabled=True))

    assert decision.action == "REJECT"
    assert decision.retry_action is None


def test_autopilot_pauses_when_required_qc_is_missing():
    components = _pass_components()
    del components["temporal"]

    decision = decide_candidate(
        _candidate(components=components), AutopilotConfig(enabled=True)
    )

    assert decision.action == "WAIT"
    assert decision.wait_reason == "MANDATORY_QC_MISSING"


def test_autopilot_does_not_treat_proposed_events_as_confirmed_by_default():
    decision = decide_candidate(
        _candidate(components=_pass_components(), proposed=["event-a"]),
        AutopilotConfig(enabled=True, auto_confirm_events=False),
    )

    assert decision.action == "APPROVE"
    assert decision.confirmed_event_ids == ()
