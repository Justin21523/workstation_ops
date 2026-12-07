from __future__ import annotations

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.production.qc_policy import (
    AutomaticDecision,
    AutopilotMode,
    QCPolicyProfile,
    decide_quality,
)
from h3_studio.production.quality_run import (
    get_or_create_quality_run,
    record_quality_decision,
    stop_quality_run,
)


def _components(*, voice_status: str = "PASS") -> dict[str, dict[str, object]]:
    return {
        "media": {"status": "PASS"},
        "speech_adherence": {"status": "PASS"},
        "temporal": {"status": "PASS"},
        "canonical_provenance": {"status": "PASS"},
        "visual_continuity": {"status": "PASS"},
        "voice_identity": {"status": voice_status, "code": "NO_VALIDATED_STACK"},
        "perceptual_continuity": {"status": "PASS"},
    }


def test_strict_acceptance_holds_when_voice_identity_is_not_evaluated() -> None:
    decision = decide_quality(
        components=_components(voice_status="NOT_EVALUATED"),
        profile=QCPolicyProfile.STRICT_ACCEPTANCE,
        mode=AutopilotMode.AUTONOMOUS_ACCEPTANCE,
        overall_status="PASS",
    )

    assert decision.decision is AutomaticDecision.HOLD_FOR_HUMAN
    assert decision.reason == "STRICT_PROFILE_HAS_UNEVALUATED_QC"


def test_assisted_mode_auto_rejects_but_never_auto_approves() -> None:
    blocking = _components()
    blocking["speech_adherence"] = {
        "status": "BLOCKING",
        "code": "UNEXPECTED_SPEECH_DETECTED",
    }

    reject = decide_quality(
        components=blocking,
        profile=QCPolicyProfile.SAFE_PRODUCTION,
        mode=AutopilotMode.ASSISTED,
    )
    approve = decide_quality(
        components=_components(),
        profile=QCPolicyProfile.SAFE_PRODUCTION,
        mode=AutopilotMode.ASSISTED,
    )

    assert reject.decision is AutomaticDecision.AUTO_REJECT
    assert approve.decision is AutomaticDecision.HOLD_FOR_HUMAN
    assert approve.reason == "ASSISTED_MODE_NEVER_AUTO_APPROVES"


def test_quality_run_records_decisions_idempotently(session) -> None:
    project = Project(name="F11", slug="f11")
    episode = Episode(project=project, episode_number=1, title="Run")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.REVIEW_PENDING)
    candidate = Candidate(clip=clip, candidate_number=1, status=CandidateStatus.REVIEW_PENDING)
    session.add(project)
    session.commit()

    run = get_or_create_quality_run(
        session,
        project_id=project.id,
        episode_id=episode.id,
        mode=AutopilotMode.AUTONOMOUS_ACCEPTANCE,
        policy_profile=QCPolicyProfile.STRICT_ACCEPTANCE,
        run_key="f11-test-run",
        max_decisions=2,
    )
    first = record_quality_decision(
        session,
        run=run,
        candidate=candidate,
        decision="AUTO_REJECT",
        overall_status="BLOCKING",
        reason_codes=("UNEXPECTED_SPEECH_DETECTED",),
        retry_action="REROLL",
    )
    second = record_quality_decision(
        session,
        run=run,
        candidate=candidate,
        decision="AUTO_REJECT",
        overall_status="BLOCKING",
        reason_codes=("UNEXPECTED_SPEECH_DETECTED",),
        retry_action="REROLL",
    )

    assert second.id == first.id
    assert run.metrics_json["decisions"] == 1
    assert run.metrics_json["auto_rejected"] == 1
    assert run.metrics_json["rerolls"] == 1


def test_stopped_quality_run_is_not_reused_for_a_new_autopilot_session(session) -> None:
    project = Project(name="F11 restart", slug="f11-restart")
    episode = Episode(project=project, episode_number=1, title="Run")
    session.add(project)
    session.commit()

    kwargs = {
        "project_id": project.id,
        "episode_id": episode.id,
        "mode": AutopilotMode.AUTONOMOUS_ACCEPTANCE,
        "policy_profile": QCPolicyProfile.STRICT_ACCEPTANCE,
    }
    first = get_or_create_quality_run(session, **kwargs)
    stop_quality_run(session, first, reason="USER_STOP")
    session.commit()

    second = get_or_create_quality_run(session, **kwargs)
    assert second.id != first.id
    assert second.status == "RUNNING"
    assert first.status == "STOPPED"
