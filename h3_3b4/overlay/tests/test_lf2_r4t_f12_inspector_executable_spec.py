"""Regression test for LF2-R4T-F12 live-run finding: inspector-metadata must
accept a real persisted Candidate's ExecutableClipSpec, not just the strict
base ClipSpec.

Found live: a real Candidate created via ``compile_llm_proposal`` always
persists ``proposal_sha256``/``compiled_authority_hash``/``compiler_version``/
``field_provenance`` in ``clip_spec_json``. The inspector-metadata route
previously validated that dict against the strict base ``ClipSpec`` (which
forbids extra fields), so every real Candidate 422'd on inspection --
discovered on the first live Luca episode Clip 1 attempt after the
LF2-R4T-PROMPT-CLOSURE-R2 fix landed.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_startup_recovery(_application: object) -> RecoverySummary:
    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


def _executable_clip_spec_json() -> dict[str, object]:
    return {
        "purpose": "Establish arrival.",
        "story_intent": "Luca arrives and pauses.",
        "style": "cinematic",
        "continuity": "alone on the street",
        "camera": "medium wide",
        "actions": "walks up, slows down",
        "audio": "ambience only",
        "ending_state": "standing still",
        "dialogue_turns": [],
        "bindings": [
            {
                "speaker_key": "s1",
                "subject_index": 1,
                "character_label": "luca",
                "picture_slot_indexes": [1],
                "audio_slot_index": 1,
            }
        ],
        "first_speaker": None,
        "last_speaker": None,
        # ExecutableClipSpec-only fields -- a real persisted Candidate
        # always carries these.
        "proposal_sha256": "a" * 64,
        "compiled_authority_hash": "b" * 64,
        "compiler_version": "r4t-f7-v1",
        "field_provenance": {"purpose": "LLM_PROPOSAL", "bindings": "REFERENCE_AUTHORITY"},
    }


def test_inspector_metadata_accepts_real_executable_clip_spec(tmp_path: Path) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'inspector.db'}",
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)

    with application.state.session_factory() as session:
        project = Project(name="Inspector", slug="inspector")
        episode = Episode(project=project, episode_number=1, title="Episode")
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.PREPARED,
            final_prompt="safe prompt",
            seed=42,
            clip_spec_json=_executable_clip_spec_json(),
            qc_review_json={},
        )
        session.add(project)
        session.add(candidate)
        session.commit()
        candidate_id = candidate.id

    with TestClient(application) as client:
        response = client.get(f"/api/v1/planning/candidates/{candidate_id}/inspector-metadata")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["clip_spec"]["field_provenance"] == {
        "purpose": "LLM_PROPOSAL",
        "bindings": "REFERENCE_AUTHORITY",
    }


def test_inspector_metadata_still_rejects_a_genuinely_malformed_spec(tmp_path: Path) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'inspector_bad.db'}",
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)

    with application.state.session_factory() as session:
        project = Project(name="InspectorBad", slug="inspector-bad")
        episode = Episode(project=project, episode_number=1, title="Episode")
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.PREPARED,
            final_prompt="safe prompt",
            seed=42,
            clip_spec_json={"purpose": "missing required fields"},
            qc_review_json={},
        )
        session.add(project)
        session.add(candidate)
        session.commit()
        candidate_id = candidate.id

    with TestClient(application) as client:
        response = client.get(f"/api/v1/planning/candidates/{candidate_id}/inspector-metadata")

    assert response.status_code == 422
    assert "invalid ClipSpec" in response.json()["detail"]
