"""LF2-R4T-F14-B3-2 -- confirmed memory deltas wired into the REAL backend
approval API (CandidateApproveRequest -> ReviewEvidence -> execute_review_
command -> CandidateApprovalObservation -> approve_candidate ->
commit_verified_candidate_approval -> MEMORY_DELTA_CONFIRMED StoryEvents ->
StoryMemory). Uses a disposable per-test SQLite database (never the real
Luca canonical history) via FastAPI's TestClient, mirroring the existing
test_lf2_r4t_f9_contracts.py fixture pattern.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    StoryEvent,
    WorkflowProfile,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus, StoryEventType, WorkflowMode
from h3_studio.main import create_app

_BINDINGS = [
    {
        "speaker_key": "s1", "subject_index": 1, "character_label": "luca",
        "entity_key": "luca", "audio_slot_index": 1, "picture_slot_indexes": [1],
    },
    {
        "speaker_key": "s2", "subject_index": 2, "character_label": "alberto",
        "entity_key": "alberto", "audio_slot_index": 2, "picture_slot_indexes": [2],
    },
]

_CLIP_SPEC_JSON = {
    "bindings": _BINDINGS,
    "actions": "Luca and Alberto stand at the harbor rail, talking quietly.",
    "dialogue_turns": [
        {"order": 1, "speaker_key": "s1", "text": "Marco knows astronomy, you know."},
        {"order": 2, "speaker_key": "s2", "text": "Does he now."},
    ],
}


async def _no_startup_recovery(*args, **kwargs):
    return None


def _make_app(tmp_path: Path) -> FastAPI:
    database_path = tmp_path / "studio.db"
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{database_path}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _seed_candidate(
    application: FastAPI,
    cand_id: uuid.UUID,
    *,
    clip_spec_json: dict[str, Any] | None = None,
) -> uuid.UUID:
    output_root = application.state.settings.resolved_comfyui_output_root
    video_relative = f"b3-2/video/{cand_id.hex[:8]}.mp4"
    latent_relative = f"b3-2/latent/{cand_id.hex[:8]}.safetensors"
    video_source = output_root / video_relative
    latent_source = output_root / latent_relative
    video_source.parent.mkdir(parents=True, exist_ok=True)
    latent_source.parent.mkdir(parents=True, exist_ok=True)
    video_source.write_bytes(b"video-bytes")
    latent_source.write_bytes(b"latent-bytes")
    with application.state.session_factory() as session:
        project = Project(name="F14-B3-2 Test Project", slug=f"b3-2-test-{cand_id.hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(project_id=project.id, episode_number=1, title="F14-B3-2 Test")
        session.add(episode)
        session.flush()
        clip = Clip(
            episode_id=episode.id,
            clip_index=1,
            status=ClipStatus.REVIEW_PENDING,
            purpose="introduce",
        )
        session.add(clip)
        session.flush()
        profile = WorkflowProfile(
            project_id=project.id,
            key="h3_start_voicelock",
            display_name="H3 Start VoiceLock",
            backend_key="h3_start_voicelock",
            mode=WorkflowMode.START,
            is_active=True,
            version=1,
        )
        session.add(profile)
        session.flush()
        candidate = Candidate(
            id=cand_id,
            clip_id=clip.id,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            seed=51002,
            workflow_profile_id=profile.id,
            workflow_profile_version=1,
            video_path=video_relative,
            latent_path=latent_relative,
            clip_spec_json=clip_spec_json or {},
            qc_review_json={
                "candidate_quality_report": {
                    "components": {
                        "speech_adherence": {"status": "PASS", "classification": "NO_SPEECH"}
                    }
                }
            },
            output_metadata_json={
                "video_artifact": {
                    "node_id": "92", "output_key": "video", "filename": f"{cand_id.hex[:8]}.mp4",
                    "metadata": {
                        "width": 736, "height": 416, "fps": 24, "sample_rate": 32000,
                        "duration_sec": 5.166667, "audio_codec": "aac",
                    },
                }
            },
        )
        session.add(candidate)
        session.commit()
        return episode.id


def _approve_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "actual_ending_state": {"story_state": {"location": "harbor"}},
        "checklist": {
            "character_identity_acceptable": True,
            "voice_identity_acceptable": True,
            "speaker_mouth_behavior_acceptable": True,
            "quality_no_critical_failure": True,
            "ending_state_usable": True,
        },
    }
    body.update(overrides)
    return body


def _memory_events(application: FastAPI, cand_id: uuid.UUID) -> list[StoryEvent]:
    with application.state.session_factory() as session:
        return list(session.scalars(
            select(StoryEvent).where(
                StoryEvent.aggregate_type == "CANDIDATE",
                StoryEvent.aggregate_id == str(cand_id),
                StoryEvent.event_type == StoryEventType.MEMORY_DELTA_CONFIRMED,
            ).order_by(StoryEvent.sequence_number)
        ))


def _story_memory(application: FastAPI, episode_id: uuid.UUID) -> dict[str, Any]:
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        return dict((episode.story_projection.memory_json if episode.story_projection else {}) or {})


_KNOWLEDGE_DELTA = {
    "kind": "KNOWLEDGE_DELTA", "operation": "CREATE", "entity_key": "alberto",
    "epistemic_status": "WAS_TOLD", "fact_summary": "Marco knows astronomy",
    "evidence_source": "DIALOGUE_TURN", "evidence_detail": "Clip 1 dialogue",
    "evidence_dialogue_turn_order": 1,
}
_WORLD_FACT_DELTA = {
    "kind": "WORLD_FACT_DELTA", "operation": "CREATE", "fact_summary": "The harbor tariffs changed",
    "evidence_source": "APPROVED_ACTION", "evidence_detail": "notice board shown in the approved render",
}
_RELATIONSHIP_DELTA = {
    "kind": "RELATIONSHIP_DELTA", "entity_a": "luca", "entity_b": "alberto",
    "resulting_current_tension": "Alberto is quietly unsettled by Luca's mention of Marco",
    "evidence_source": "DIALOGUE_TURN", "evidence_detail": "Clip 1 dialogue", "evidence_dialogue_turn_order": 2,
}
_PROMISE_DELTA = {
    "kind": "PROMISE_DELTA", "operation": "CREATE", "speaker": "luca", "target": "alberto",
    "content": "show the telescope tonight", "evidence_source": "DIALOGUE_TURN",
    "evidence_detail": "Clip 1 dialogue", "evidence_dialogue_turn_order": 1,
}


# A/B/C/D bundled: knowledge CREATE + world-fact CREATE + relationship
# resulting-state update + promise CREATE, through the REAL production
# route end to end.
def test_real_route_end_to_end_confirmed_memory_deltas(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    episode_id = _seed_candidate(application, cand_id, clip_spec_json=_CLIP_SPEC_JSON)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{cand_id}/approve-and-continue",
            json=_approve_body(confirmed_memory_deltas=[
                _KNOWLEDGE_DELTA, _WORLD_FACT_DELTA, _RELATIONSHIP_DELTA, _PROMISE_DELTA,
            ]),
        )
    assert response.status_code == 200, response.text

    events = _memory_events(application, cand_id)
    assert len(events) == 4

    memory = _story_memory(application, episode_id)
    assert memory["character_knowledge"]["alberto"][0]["fact_summary"] == "Marco knows astronomy"
    assert len(memory["established_facts"]) == 1
    assert memory["established_facts"][0]["fact_summary"] == "The harbor tariffs changed"
    assert memory["relationship_state"]["alberto:luca"]["current_tension"] == (
        "Alberto is quietly unsettled by Luca's mention of Marco"
    )
    assert len(memory["promises_and_commitments"]) == 1
    assert memory["promises_and_commitments"][0]["content"] == "show the telescope tonight"

    # StoryLedgerEntry and StoryMemory must not diverge (sec. 20): the
    # per-Clip actual_ending_state carries the same confirmed content.
    with application.state.session_factory() as session:
        clip = session.scalar(select(Clip).where(Clip.episode_id == episode_id))
        assert clip.actual_ending_state_json["character_states"]["alberto"]["knowledge"] == [
            "Marco knows astronomy"
        ]
        assert clip.actual_ending_state_json["relationship_states"][0]["current_tension"] == (
            "Alberto is quietly unsettled by Luca's mention of Marco"
        )


# E. Empty-delta approval remains byte/behavior compatible.
def test_empty_confirmed_memory_deltas_approves_normally(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    episode_id = _seed_candidate(application, cand_id, clip_spec_json=_CLIP_SPEC_JSON)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{cand_id}/approve-and-continue",
            json=_approve_body(confirmed_memory_deltas=[]),
        )
    assert response.status_code == 200, response.text
    assert _memory_events(application, cand_id) == []
    # story_projection is lazily created by the pre-existing CANDIDATE_APPROVED/
    # CANONICAL_STATE_UPDATED/PACING_EVALUATED events regardless of B3 --
    # what matters is every StoryMemory field stays at its untouched default.
    memory = _story_memory(application, episode_id)
    assert memory["character_knowledge"] == {}
    assert memory["relationship_state"] == {}
    assert memory["established_facts"] == []
    assert memory["promises_and_commitments"] == []
    assert memory["callbacks"] == []
    assert memory["unresolved_threads"] == []


def test_confirmed_memory_deltas_field_omitted_entirely_still_approves(tmp_path: Path) -> None:
    # No confirmed_memory_deltas key at all in the request body -- exactly
    # what every pre-B3 caller sends.
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id, clip_spec_json=_CLIP_SPEC_JSON)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{cand_id}/approve-and-continue",
            json=_approve_body(),
        )
    assert response.status_code == 200, response.text
    assert _memory_events(application, cand_id) == []


# F. Malformed/unknown Entity rejection.
def test_unknown_entity_rejects_the_whole_approval(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id, clip_spec_json=_CLIP_SPEC_JSON)

    bad_delta = {**_KNOWLEDGE_DELTA, "entity_key": "marco"}  # not in this Candidate's bindings
    with TestClient(application, raise_server_exceptions=False) as client:
        response = client.post(
            f"/api/v1/review/candidates/{cand_id}/approve-and-continue",
            json=_approve_body(confirmed_memory_deltas=[bad_delta]),
        )
    assert response.status_code >= 400, response.text
    assert _memory_events(application, cand_id) == []
    with application.state.session_factory() as session:
        candidate = session.get(Candidate, cand_id)
        assert candidate.status is CandidateStatus.REVIEW_PENDING


# G. Invalid target_stable_id rejection.
def test_invalid_target_stable_id_rejects_the_whole_approval(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id, clip_spec_json=_CLIP_SPEC_JSON)

    bad_delta = {
        "kind": "KNOWLEDGE_DELTA", "operation": "UPDATE", "target_stable_id": "does-not-exist",
        "entity_key": "alberto", "epistemic_status": "KNOWS_TRUE", "fact_summary": "x",
        "evidence_source": "REVIEWER_CONFIRMATION", "evidence_detail": "y",
    }
    with TestClient(application, raise_server_exceptions=False) as client:
        response = client.post(
            f"/api/v1/review/candidates/{cand_id}/approve-and-continue",
            json=_approve_body(confirmed_memory_deltas=[bad_delta]),
        )
    assert response.status_code >= 400, response.text
    assert _memory_events(application, cand_id) == []


# I. Approval failure rolls everything back (StoryLedgerEntry, StoryEvent,
# candidate/clip status all untouched by a rejected batch).
def test_failed_memory_delta_validation_leaves_no_partial_canonical_state(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    episode_id = _seed_candidate(application, cand_id, clip_spec_json=_CLIP_SPEC_JSON)

    bad_delta = {**_KNOWLEDGE_DELTA, "entity_key": "marco"}
    with TestClient(application, raise_server_exceptions=False) as client:
        response = client.post(
            f"/api/v1/review/candidates/{cand_id}/approve-and-continue",
            json=_approve_body(confirmed_memory_deltas=[bad_delta]),
        )
    assert response.status_code >= 400

    with application.state.session_factory() as session:
        clip = session.scalar(select(Clip).where(Clip.episode_id == episode_id))
        assert clip.status is ClipStatus.REVIEW_PENDING
        assert clip.canonical_candidate_id is None
        from h3_studio.db.models import StoryLedgerEntry
        ledger = session.scalar(select(StoryLedgerEntry).where(StoryLedgerEntry.clip_id == clip.id))
        assert ledger is None


# J. Committed approval retry creates zero duplicate events.
def test_retry_with_identical_deltas_creates_zero_duplicate_events(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id, clip_spec_json=_CLIP_SPEC_JSON)
    body = _approve_body(confirmed_memory_deltas=[_KNOWLEDGE_DELTA])

    with TestClient(application) as client:
        first = client.post(f"/api/v1/review/candidates/{cand_id}/approve-and-continue", json=body)
        assert first.status_code == 200, first.text
        first_events = _memory_events(application, cand_id)
        assert len(first_events) == 1

        second = client.post(f"/api/v1/review/candidates/{cand_id}/approve-and-continue", json=body)
        assert second.status_code == 200, second.text
        second_events = _memory_events(application, cand_id)
        assert len(second_events) == 1
        assert second_events[0].id == first_events[0].id


# K. Conflicting post-approval retry does not mutate canonical history.
def test_conflicting_retry_is_rejected_and_does_not_mutate_canon(tmp_path: Path) -> None:
    # Q1: the existing ProductionCommand payload hash now distinguishes an
    # exact idempotent HTTP retry from conflicting review evidence after the
    # Candidate is APPROVED. The latter must be a deterministic conflict,
    # never a successful-looking no-op.
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id, clip_spec_json=_CLIP_SPEC_JSON)

    with TestClient(application, raise_server_exceptions=False) as client:
        first = client.post(
            f"/api/v1/review/candidates/{cand_id}/approve-and-continue",
            json=_approve_body(confirmed_memory_deltas=[_KNOWLEDGE_DELTA]),
        )
        assert first.status_code == 200, first.text

        conflicting_delta = {**_KNOWLEDGE_DELTA, "fact_summary": "a completely different claim"}
        same_key_retry = client.post(
            f"/api/v1/review/candidates/{cand_id}/approve-and-continue",
            json=_approve_body(confirmed_memory_deltas=[conflicting_delta]),
        )
    assert same_key_retry.status_code == 409, same_key_retry.text
    assert "CONFLICTING_APPROVAL_RETRY" in same_key_retry.text
    assert len(_memory_events(application, cand_id)) == 1

    # Preferred bar: approve_candidate() called directly (bypassing the
    # ProductionCommand-level shortcut) surfaces an explicit conflict error
    # and still does not mutate canon.
    from h3_studio.production.candidate_approval import (
        CandidateApprovalError,
        CandidateApprovalObservation,
        approve_candidate,
    )
    from h3_studio.production.canonical_storage import CanonicalStorage
    from h3_studio.story.schemas import ConfirmedKnowledgeDelta

    with application.state.session_factory() as session:
        storage = CanonicalStorage.from_settings(application.state.settings)
        try:
            approve_candidate(
                session, storage, cand_id,
                observation=CandidateApprovalObservation(
                    actual_ending_state={"story_state": {"location": "harbor"}},
                    confirmed_memory_deltas=(ConfirmedKnowledgeDelta.model_validate(conflicting_delta),),
                ),
            )
            raised = False
        except CandidateApprovalError:
            raised = True
        assert raised, "a conflicting confirmed_memory_deltas retry must raise, not silently succeed"

    events = _memory_events(application, cand_id)
    assert len(events) == 1
    assert events[0].payload_json["delta"]["fact_summary"] == "Marco knows astronomy"
    assert events[0].payload_json["delta"]["fact_summary"] == "Marco knows astronomy"


# H. Rejected Candidate creates no memory event.
def test_rejected_candidate_creates_no_memory_event(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id, clip_spec_json=_CLIP_SPEC_JSON)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{cand_id}/reject-and-retry",
            json={"reasons": ["QUALITY_ISSUE"], "reason": "bad render"},
        )
    assert response.status_code in (200, 201, 422)  # a real reroll may fail downstream (no ComfyUI in tests)
    assert _memory_events(application, cand_id) == []
