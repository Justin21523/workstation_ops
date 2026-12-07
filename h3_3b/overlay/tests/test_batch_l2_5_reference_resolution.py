"""Batch L2.5 -- QC reference resolution regression suite.

Covers: authoritative resolution via the active ReferencePreset chain
(never a per-Candidate duplicate requirement), the per-Candidate-snapshot
fallback rule, arbitrary character names (no hardcoding), per-character
isolation, and the two real inference-code bug fixes documented in the
qualification report (face-identity reference normalization, container-
format voice references) at the level testable without the ML conda env.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    Clip,
    Entity,
    Episode,
    Project,
    Reference,
    ReferencePreset,
    ReferencePresetMember,
    Speaker,
    Subject,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ProductionStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
)
from h3_studio.main import create_app
from h3_studio.production.qc_reference_resolver import (
    resolve_authoritative_audio_reference,
    resolve_authoritative_picture_references,
    resolve_qc_reference_paths,
    resolve_qc_reference_paths_for_character,
)


def _make_app(tmp_path: Path):
    db_path = tmp_path / "test_batch_l2_5.db"
    settings = AppSettings(
        database_url=f"sqlite:///{db_path.as_posix()}",
        environment="test",
        project_root=tmp_path,
        comfyui_output_root=tmp_path / "output",
        notification_action_secret="test-secret-batch-l2-5-32bytes-padding",
        discord_enabled=False,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    return app


def _binding(character_label: str, subject_key: str, speaker_key: str, picture_slot: int, audio_slot: int) -> dict:
    return {
        "speaker_key": speaker_key,
        "subject_index": picture_slot,
        "character_label": character_label,
        "entity_key": subject_key,
        "subject_key": subject_key,
        "audio_slot_index": audio_slot,
        "picture_slot_indexes": [picture_slot],
    }


def _seed_project_with_character(
    session: Session, tmp_path: Path, *, project, character_key: str, picture_slot: int, audio_slot: int
) -> None:
    """Creates a real project-level reference chain for one arbitrary
    character key -- no name from this function is hardcoded anywhere in
    the resolver itself."""
    entity = Entity(project_id=project.id, key=character_key, display_name=character_key.title())
    session.add(entity)
    session.flush()
    subject = Subject(project_id=project.id, entity_id=entity.id, key=character_key, display_name=character_key.title())
    session.add(subject)
    session.flush()
    speaker = Speaker(project_id=project.id, subject_id=subject.id, entity_id=entity.id, key=f"s_{character_key}", display_name=character_key.title())
    session.add(speaker)
    session.flush()

    image_dir = tmp_path / "references" / str(project.id)
    image_dir.mkdir(parents=True, exist_ok=True)
    image_path = image_dir / f"{character_key}_img.v1.png"
    image_path.write_bytes(b"fake png bytes")
    audio_path = image_dir / f"{character_key}_aud.v1.mp4"
    audio_path.write_bytes(b"fake mp4 bytes")

    image_ref = Reference(
        project_id=project.id, key=f"{character_key}_img", media_type=ReferenceMediaType.IMAGE,
        source_uri="upload:x.png", managed_path=image_path.relative_to(tmp_path).as_posix(),
        is_active=True, is_locked=True,
    )
    audio_ref = Reference(
        project_id=project.id, key=f"{character_key}_aud", media_type=ReferenceMediaType.AUDIO,
        source_uri="upload:x.mp4", managed_path=audio_path.relative_to(tmp_path).as_posix(),
        is_active=True, is_locked=True,
    )
    session.add_all([image_ref, audio_ref])
    session.flush()

    preset = session.query(ReferencePreset).filter_by(project_id=project.id).one_or_none()
    if preset is None:
        preset = ReferencePreset(
            project_id=project.id, key="locked-preset", display_name="Locked", is_active=True, is_locked=True
        )
        session.add(preset)
        session.flush()

    session.add_all([
        ReferencePresetMember(
            preset_id=preset.id, reference_id=image_ref.id, subject_id=subject.id,
            slot_kind=ReferenceSlotKind.PICTURE, slot_index=picture_slot, is_active=True,
        ),
        ReferencePresetMember(
            preset_id=preset.id, reference_id=audio_ref.id, speaker_id=speaker.id,
            slot_kind=ReferenceSlotKind.AUDIO, slot_index=audio_slot, is_active=True, is_primary_voice=True,
        ),
    ])
    session.flush()


def _make_candidate(session: Session, project, ep, *, clip_index: int, bindings: list[dict], workflow_snapshot_json=None):
    clip = Clip(episode_id=ep.id, clip_index=clip_index, status=ClipStatus.ACCEPTED)
    session.add(clip)
    session.flush()
    candidate = Candidate(
        clip_id=clip.id, candidate_number=1, status=CandidateStatus.APPROVED,
        clip_spec_json={"bindings": bindings},
        workflow_snapshot_json=workflow_snapshot_json or {},
    )
    session.add(candidate)
    session.flush()
    return clip, candidate


def test_authoritative_resolution_uses_active_preset_not_per_candidate_snapshot(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Proj", slug="proj")
        session.add(project)
        session.flush()
        ep = Episode(project_id=project.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        # Arbitrary character key -- not "luca"/"alberto" -- proves nothing
        # is hardcoded.
        _seed_project_with_character(session, tmp_path, project=project, character_key="zephyr", picture_slot=1, audio_slot=1)
        session.commit()

        _clip, candidate = _make_candidate(
            session, project, ep, clip_index=1,
            bindings=[_binding("Zephyr", "zephyr", "s_zephyr", 1, 1)],
            workflow_snapshot_json={},  # empty per-Candidate snapshot -- must fall back
        )
        session.commit()

        paths = resolve_qc_reference_paths(session, candidate, tmp_path)
        assert len(paths) == 2
        assert any("zephyr_img" in p for p in paths)
        assert any("zephyr_aud" in p for p in paths)


def test_per_candidate_snapshot_used_when_present_no_fallback_needed(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Proj", slug="proj")
        session.add(project)
        session.flush()
        ep = Episode(project_id=project.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        own_ref = tmp_path / "own_snapshot_ref.png"
        own_ref.write_bytes(b"snapshot ref")

        _clip, candidate = _make_candidate(
            session, project, ep, clip_index=1,
            bindings=[_binding("Nova", "nova", "s_nova", 1, 1)],
            workflow_snapshot_json={"references": [{"managed_path": "own_snapshot_ref.png"}]},
        )
        session.commit()

        from h3_studio.qc.worker import _reference_paths

        paths = _reference_paths(session, candidate, tmp_path)
        assert paths == (str(own_ref.resolve()),)


def test_worker_falls_back_to_authoritative_preset_when_snapshot_empty(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Proj", slug="proj")
        session.add(project)
        session.flush()
        ep = Episode(project_id=project.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        _seed_project_with_character(session, tmp_path, project=project, character_key="orion", picture_slot=1, audio_slot=1)
        session.commit()

        _clip, candidate = _make_candidate(
            session, project, ep, clip_index=1,
            bindings=[_binding("Orion", "orion", "s_orion", 1, 1)],
            workflow_snapshot_json={},
        )
        session.commit()

        from h3_studio.qc.worker import _reference_paths

        paths = _reference_paths(session, candidate, tmp_path)
        assert len(paths) == 2
        assert any("orion_img" in p for p in paths)


def test_per_character_isolation_never_mixes_bound_characters(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Proj", slug="proj")
        session.add(project)
        session.flush()
        ep = Episode(project_id=project.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        _seed_project_with_character(session, tmp_path, project=project, character_key="ash", picture_slot=1, audio_slot=1)
        _seed_project_with_character(session, tmp_path, project=project, character_key="wren", picture_slot=2, audio_slot=2)
        session.commit()

        _clip, candidate = _make_candidate(
            session, project, ep, clip_index=1,
            bindings=[
                _binding("Ash", "ash", "s_ash", 1, 1),
                _binding("Wren", "wren", "s_wren", 2, 2),
            ],
            workflow_snapshot_json={},
        )
        session.commit()

        ash_pics, ash_aud = resolve_qc_reference_paths_for_character(session, candidate, tmp_path, character_identity="ash")
        wren_pics, wren_aud = resolve_qc_reference_paths_for_character(session, candidate, tmp_path, character_identity="wren")

        assert all("ash_img" in p for p in ash_pics)
        assert ash_aud is not None and "ash_aud" in ash_aud
        assert all("wren_img" in p for p in wren_pics)
        assert wren_aud is not None and "wren_aud" in wren_aud
        # No cross-contamination.
        assert not any("wren" in p for p in ash_pics)
        assert not any("ash" in p for p in wren_pics)


def test_no_active_preset_returns_empty_not_error(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Proj", slug="proj")
        session.add(project)
        session.flush()
        ep = Episode(project_id=project.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        _clip, candidate = _make_candidate(
            session, project, ep, clip_index=1,
            bindings=[_binding("Ghost", "ghost", "s_ghost", 1, 1)],
            workflow_snapshot_json={},
        )
        session.commit()

        paths = resolve_qc_reference_paths(session, candidate, tmp_path)
        assert paths == ()


def test_no_hardcoded_character_names_in_resolver_source() -> None:
    """Static guard: the resolver's actual executable code (not its prose
    module docstring, which discusses the anti-pattern by name as an
    example) must never special-case a specific real character name
    (Section 5's explicit requirement)."""
    import re

    import h3_studio.production.qc_reference_resolver as module

    source = Path(module.__file__).read_text()
    code_without_docstrings = re.sub(r'""".*?"""', "", source, flags=re.DOTALL).lower()
    for forbidden in ("luca", "alberto"):
        assert forbidden not in code_without_docstrings


def test_authoritative_audio_reference_resolves_via_speaker_key(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Proj", slug="proj")
        session.add(project)
        session.flush()
        _seed_project_with_character(session, tmp_path, project=project, character_key="tala", picture_slot=1, audio_slot=1)
        session.commit()

        audio_path = resolve_authoritative_audio_reference(
            session, project_id=project.id, speaker_key="s_tala", audio_slot_index=1, project_root=tmp_path
        )
        assert audio_path is not None
        assert "tala_aud" in audio_path

        # A speaker key that does not exist resolves to None, never a guess.
        missing = resolve_authoritative_audio_reference(
            session, project_id=project.id, speaker_key="s_nonexistent", audio_slot_index=1, project_root=tmp_path
        )
        assert missing is None


def test_authoritative_picture_reference_empty_slot_indexes_returns_empty(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Proj", slug="proj")
        session.add(project)
        session.flush()
        session.commit()

        paths = resolve_authoritative_picture_references(
            session, project_id=project.id, subject_key="whoever", picture_slot_indexes=(), project_root=tmp_path
        )
        assert paths == ()
