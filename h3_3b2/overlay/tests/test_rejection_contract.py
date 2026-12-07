from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Candidate, Clip, Episode, ProductionCommand, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.main import create_app
from h3_studio.production.rejection_contract import (
    build_rejection_reason,
    rejection_indicates_unwanted_speech,
)


def test_rejection_reason_accepts_codes_and_desktop_labels() -> None:
    assert build_rejection_reason(["Visual Glitch", "WRONG_SPEAKER"]) == (
        "VISUAL_GLITCH; WRONG_SPEAKER"
    )
    assert build_rejection_reason([], free_text="  custom note  ") == "custom note"
    assert build_rejection_reason(["OTHER", "OTHER"]) == "OTHER"


def test_unwanted_speech_reason_is_detected() -> None:
    """LF2-R4T-F13 real-production finding: the SILENT-preservation retry
    contract must only fire for a rejection that actually names a
    speech-related problem, not merely because the parent Candidate was
    silent for an unrelated reason (a Candidate rejected e.g. for
    VISUAL_GLITCH or a self-contradictory audio field must be free to
    regenerate WITH dialogue when the Beat's required event needs it)."""
    assert rejection_indicates_unwanted_speech("UNEXPECTED_SPEECH") is True
    assert rejection_indicates_unwanted_speech("WRONG_SPEAKER; some note") is True
    assert rejection_indicates_unwanted_speech("VISUAL_GLITCH") is False
    assert rejection_indicates_unwanted_speech("QUALITY_ISSUE; audio field narrated speech") is False
    assert rejection_indicates_unwanted_speech(None) is False
    assert rejection_indicates_unwanted_speech("") is False


def _make_app(tmp_path: Path) -> FastAPI:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{tmp_path / 'reject.db'}",
        comfyui_output_root=tmp_path / "comfyui-output",
    )
    app = create_app(settings, startup_recovery=lambda *_args, **_kwargs: None)
    Base.metadata.create_all(app.state.engine)
    return app


@pytest.mark.asyncio
async def test_silent_candidate_rejected_for_non_speech_reason_is_free_to_regenerate_with_dialogue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LF2-R4T-F13 real-production finding: a silent Candidate rejected for
    a reason unrelated to unwanted speech (e.g. a self-contradictory audio
    field, or any other quality issue) must NOT have the regeneration
    forced back into SILENT -- the Beat's required event may genuinely need
    real dialogue this time."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Silent Reject", slug=f"silent-reject-{uuid.uuid4().hex[:8]}")
        episode = Episode(project=project, episode_number=1, title="Silent Reject", target_runtime_sec=30)
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.REVIEW_PENDING)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            video_path="video.mp4",
            latent_path="latent.safetensors",
            clip_spec_json={"dialogue_turns": []},
        )
        session.add(candidate)
        session.commit()
        candidate_id = candidate.id

    captured: dict[str, object] = {}

    async def fake_auto_produce_next(request, episode_id, **kwargs):
        captured["creative_direction"] = kwargs.get("creative_direction")

        class _Result:
            run_id = None
            candidate_id = None
            submitted = False
            status = "PENDING"

        return _Result()

    monkeypatch.setattr(
        "h3_studio.production.continuous_production.auto_produce_next",
        fake_auto_produce_next,
    )

    from h3_studio.production.review_command_service import execute_review_command

    request = type("Request", (), {"app": app})()
    await execute_review_command(
        request,
        candidate_id,
        action="reject",
        reason="QUALITY_ISSUE",
        source="DESKTOP",
        execute_phase_b=True,
    )

    assert "SILENT" not in str(captured.get("creative_direction") or "")


@pytest.mark.asyncio
async def test_silent_candidate_rejected_for_unexpected_speech_stays_silent_on_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The opposite case: a rejection that DOES name a speech-related
    problem (UNEXPECTED_SPEECH) must still force the SILENT-preservation
    contract, exactly as before this fix."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Speech Reject", slug=f"speech-reject-{uuid.uuid4().hex[:8]}")
        episode = Episode(project=project, episode_number=1, title="Speech Reject", target_runtime_sec=30)
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.REVIEW_PENDING)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            video_path="video.mp4",
            latent_path="latent.safetensors",
            clip_spec_json={"dialogue_turns": []},
        )
        session.add(candidate)
        session.commit()
        candidate_id = candidate.id

    captured: dict[str, object] = {}

    async def fake_auto_produce_next(request, episode_id, **kwargs):
        captured["creative_direction"] = kwargs.get("creative_direction")

        class _Result:
            run_id = None
            candidate_id = None
            submitted = False
            status = "PENDING"

        return _Result()

    monkeypatch.setattr(
        "h3_studio.production.continuous_production.auto_produce_next",
        fake_auto_produce_next,
    )

    from h3_studio.production.review_command_service import execute_review_command

    request = type("Request", (), {"app": app})()
    await execute_review_command(
        request,
        candidate_id,
        action="reject",
        reason="UNEXPECTED_SPEECH",
        source="DESKTOP",
        execute_phase_b=True,
    )

    assert "SILENT" in str(captured.get("creative_direction") or "")


@pytest.mark.asyncio
async def test_reject_repeated_with_different_checkboxes_reuses_one_phase_b(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Reject Idempotency", slug=f"reject-{uuid.uuid4().hex[:8]}")
        episode = Episode(project=project, episode_number=1, title="Reject", target_runtime_sec=30)
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.REVIEW_PENDING)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            video_path="video.mp4",
            latent_path="latent.safetensors",
        )
        session.add(candidate)
        session.commit()
        candidate_id = candidate.id

    from h3_studio.production.review_command_service import execute_review_command

    request = type("Request", (), {"app": app})()

    first = await execute_review_command(
        request,
        candidate_id,
        action="reject",
        reason="VISUAL_GLITCH",
        source="DESKTOP",
        execute_phase_b=False,
    )
    second = await execute_review_command(
        request,
        candidate_id,
        action="reject",
        reason="WRONG_SPEAKER",
        source="DISCORD",
        execute_phase_b=False,
    )

    assert first["phase_b_command_id"] == second["phase_b_command_id"]
    with app.state.session_factory() as session:
        command_count = session.scalar(
            select(func.count(ProductionCommand.id)).where(
                ProductionCommand.command_type == "REGENERATE_AFTER_REJECTION"
            )
        )
        candidate = session.get(Candidate, candidate_id)
        assert command_count == 1
        assert candidate is not None
        assert candidate.status is CandidateStatus.REJECTED
        assert candidate.rejection_reason == "VISUAL_GLITCH"


@pytest.mark.asyncio
async def test_completed_review_command_without_phase_b_is_repaired_idempotently(
    tmp_path: Path,
) -> None:
    """A legacy/partially committed reject must not make Retry a no-op."""
    from h3_studio.production.review_command_service import execute_review_command

    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Legacy Reject", slug=f"legacy-{uuid.uuid4().hex[:8]}")
        episode = Episode(project=project, episode_number=1, title="Legacy Reject", target_runtime_sec=30)
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.REJECTED,
            rejection_reason="VISUAL_GLITCH",
        )
        session.add(candidate)
        session.flush()
        session.add(
            ProductionCommand(
                episode_id=episode.id,
                project_id=project.id,
                candidate_id=candidate.id,
                command_type="REJECT",
                idempotency_key=f"review:reject:{candidate.id}",
                source="LEGACY_API",
                payload_hash="legacy",
                status="COMPLETE",
            )
        )
        session.commit()
        candidate_id = candidate.id

    request = type("Request", (), {"app": app})()
    result = await execute_review_command(
        request,
        candidate_id,
        action="reject",
        reason="VISUAL_GLITCH",
        source="DESKTOP",
        execute_phase_b=False,
    )

    assert result["phase_b_status"] == "PENDING"
    with app.state.session_factory() as session:
        phase_b = session.scalar(
            select(ProductionCommand).where(
                ProductionCommand.idempotency_key == f"regenerate-after-rejection:{candidate_id}"
            )
        )
        assert phase_b is not None
        assert phase_b.command_type == "REGENERATE_AFTER_REJECTION"
