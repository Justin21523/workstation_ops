from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Project, Reference, ReferenceBinding, WorkflowProfile
from h3_studio.db.session import create_database_engine, create_session_factory
from h3_studio.domain.enums import ReferenceMediaType, ReferenceSlotKind, WorkflowMode
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.reference_resolver import (
    ReferenceResolutionError,
    resolve_locked_references,
    validate_locked_speaker_graph,
)
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding


def test_resolver_uses_only_locked_project_binding(tmp_path: Path) -> None:
    settings = AppSettings(environment="test", project_root=tmp_path)
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with factory() as session:
        project = Project(name="Refs", slug="refs")
        profile = WorkflowProfile(
            project=project,
            key="start",
            display_name="Start",
            backend_key="comfyui",
            mode=WorkflowMode.START,
        )
        reference = Reference(
            project=project,
            key="subject-a-audio",
            media_type=ReferenceMediaType.AUDIO,
            source_uri="subject-a.wav",
            is_active=True,
            is_locked=True,
        )
        ReferenceBinding(
            reference=reference,
            workflow_profile=profile,
            speaker_key="subject-a",
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=2,
            is_active=True,
            is_locked=True,
        )
        session.add(project)
        session.commit()

        result = resolve_locked_references(
            session,
            project_id=project.id,
            workflow_profile_id=profile.id,
            reference_ids=(reference.id,),
        )

    assert result[0].slot_kind is ReferenceSlotKind.AUDIO
    assert result[0].slot_index == 2
    assert result[0].input_path == "subject-a.wav"


def test_resolver_rejects_unlocked_or_unsafe_reference(tmp_path: Path) -> None:
    settings = AppSettings(environment="test", project_root=tmp_path)
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with factory() as session:
        project = Project(name="Refs", slug=f"refs-{uuid.uuid4().hex[:8]}")
        profile = WorkflowProfile(
            project=project,
            key="start",
            display_name="Start",
            backend_key="comfyui",
            mode=WorkflowMode.START,
        )
        reference = Reference(
            project=project,
            key="unsafe",
            media_type=ReferenceMediaType.AUDIO,
            source_uri="../secret.wav",
            is_active=True,
            is_locked=False,
        )
        session.add(project)
        session.commit()
        with pytest.raises(ReferenceResolutionError):
            resolve_locked_references(
                session,
                project_id=project.id,
                workflow_profile_id=profile.id,
                reference_ids=(reference.id,),
            )


def test_speaker_graph_requires_locked_audio_reference(tmp_path: Path) -> None:
    settings = AppSettings(environment="test", project_root=tmp_path)
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with factory() as session:
        project = Project(name="Graph", slug="graph")
        profile = WorkflowProfile(
            project=project,
            key="start",
            display_name="Start",
            backend_key="comfyui",
            mode=WorkflowMode.START,
        )
        session.add(project)
        session.commit()
        spec = ClipSpec(
            purpose="speak",
            story_intent="advance",
            style="cinematic",
            continuity="continue",
            camera="medium",
            actions="talk",
            audio="dialogue",
            ending_state="changed",
            bindings=(
                SpeakerBinding(
                    speaker_key="S1",
                    subject_index=1,
                    character_label="A",
                    picture_slot_indexes=(1,),
                    audio_slot_index=1,
                ),
            ),
            dialogue_turns=(DialogueTurn(order=1, speaker_key="S1", text="Hello"),),
        )
        with pytest.raises(ReferenceResolutionError):
            validate_locked_speaker_graph(
                session,
                project_id=project.id,
                workflow_profile_id=profile.id,
                spec=spec,
                references=(),
            )
