"""T2-H0D -- Candidate artifact (raw + canonical) storage must not collide
across different Episodes/Projects that happen to share a Clip's
`clip_index`.

`Clip.clip_index` is unique only WITHIN one Episode
(`clip_index_per_episode` in db/models.py) -- two different Episodes
(same Project, per T2-A's sibling-Episode design, or different Projects)
can legitimately both have a Clip at e.g. index 2. Two real gaps existed:

1. Raw Candidate output (production/candidate_generation.py): the
   ComfyUI `filename_prefix` was namespaced only by bare `clip_index` +
   `candidate_number` -- no Episode or Project identity at all. Fixed by
   nesting under `ep_{episode_id.hex}`.
2. Canonical promotion destination (production/canonical_storage.py):
   `clip_{clip_index:06d}{suffix}` was namespaced only by (optionally)
   Project via T2-H0B's `storage_namespace` -- never by Episode. Two
   sibling Episodes of the SAME Project would promote to the exact same
   canonical path. Fixed with an optional `episode_id` param on
   `promote_video`/`promote_latent`, nesting under `ep_{episode_id.hex}`
   when supplied; `episode_id=None` remains byte-identical to the
   pre-fix behavior for backward compatibility.

These tests go through the real production services (`prepare_candidate_
generation` for raw output, `CanonicalStorage.promote_video`/`verify_
canonical_artifact`/`discard_created_artifact` for canonical promotion),
not a reimplementation of the path logic.
"""

from __future__ import annotations

from pathlib import Path

from _valid_contract_fixture import mock_workflow_injector, valid_contract_kwargs
from sqlalchemy.orm import Session

from h3_studio.db.models import Clip, Episode, Project, WorkflowProfile
from h3_studio.domain.enums import ClipStatus, ReferenceSlotKind, WorkflowMode
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
    prepare_candidate_generation,
)
from h3_studio.production.canonical_storage import CanonicalStorage, CanonicalStorageConflict
from h3_studio.workflows.injector import ReferenceInjection


def _reference() -> ReferenceInjection:
    return ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE,
        slot_index=1,
        input_path="project/subject_v1.png",
    )


def _start_profile(project: Project) -> WorkflowProfile:
    return WorkflowProfile(
        project=project,
        key="h3_start_voicelock",
        display_name="Start",
        backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.START,
        version=1,
        capabilities_json={
            "supports_start": True,
            "supports_continue": False,
            "supports_motion_context": False,
        },
    )


def test_raw_candidate_output_prefix_differs_across_sibling_episodes_same_clip_index(
    session: Session,
) -> None:
    """The T2-A-relevant case: two independent sibling qualification
    Episodes in the SAME Project, each with a Clip 1, must submit
    genuinely different ComfyUI output/latent prefixes -- through the
    real `prepare_candidate_generation` service, not a helper function."""
    project = Project(name="H0D", slug="h0d-sibling-episodes")
    episode_slow = Episode(project=project, episode_number=1, title="T2-A-SLOW")
    episode_fast = Episode(project=project, episode_number=2, title="T2-A-FAST")
    clip_slow = Clip(episode=episode_slow, clip_index=1, status=ClipStatus.PROMPT_READY)
    clip_fast = Clip(episode=episode_fast, clip_index=1, status=ClipStatus.PROMPT_READY)
    profile = _start_profile(project)
    session.add(project)
    session.flush()

    injector_slow = mock_workflow_injector(workflow_mode="START")
    prepare_candidate_generation(
        session,
        injector_slow,
        CandidateGenerationRequest(
            clip_id=clip_slow.id,
            workflow_profile_id=profile.id,
            seed=1,
            output_prefix="unused-caller-supplied-value",
            latent_prefix="unused-caller-supplied-value",
            references=(_reference(),),
            **valid_contract_kwargs(),
        ),
    )
    injector_fast = mock_workflow_injector(workflow_mode="START")
    prepare_candidate_generation(
        session,
        injector_fast,
        CandidateGenerationRequest(
            clip_id=clip_fast.id,
            workflow_profile_id=profile.id,
            seed=2,
            output_prefix="unused-caller-supplied-value",
            latent_prefix="unused-caller-supplied-value",
            references=(_reference(),),
            **valid_contract_kwargs(),
        ),
    )

    slow_request = injector_slow.build.call_args.args[0]
    fast_request = injector_fast.build.call_args.args[0]

    assert slow_request.output_prefix != fast_request.output_prefix
    assert slow_request.latent_prefix != fast_request.latent_prefix
    assert f"ep_{episode_slow.id.hex}" in slow_request.output_prefix
    assert f"ep_{episode_fast.id.hex}" in fast_request.output_prefix
    assert "clip_001" in slow_request.output_prefix
    assert "clip_001" in fast_request.output_prefix


def _settings(tmp_path: Path):
    from h3_studio.core.config import AppSettings

    return AppSettings(
        project_root=tmp_path / "project",
        comfyui_output_root=tmp_path / "comfyui-output",
        canonical_video_root=Path("videos/canonical"),
        canonical_latent_root=Path("latents/canonical"),
    )


def _write_source(settings, relative: str, content: bytes) -> None:
    source = settings.resolved_comfyui_output_root / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(content)


def test_canonical_promotion_same_project_sibling_episodes_do_not_collide(
    tmp_path: Path,
) -> None:
    """The severe H0D finding: canonical promotion destination was
    `clip_{clip_index:06d}{suffix}`, namespaced by Project only (via
    T2-H0B) -- never by Episode. Two sibling Episodes of the SAME
    Project both promoting a Clip 1 must resolve to different canonical
    slots and never conflict, through the real `CanonicalStorage`
    service (promote / verify / discard), not a reimplementation."""
    import uuid

    settings = _settings(tmp_path)
    storage = CanonicalStorage.from_settings(settings)  # single shared Project, as T2-A uses

    episode_slow = uuid.UUID("11111111-1111-1111-1111-111111111111")
    episode_fast = uuid.UUID("22222222-2222-2222-2222-222222222222")

    _write_source(settings, "ep_slow/clip_001/candidate_001.mp4", b"SLOW-CONTENT")
    _write_source(settings, "ep_fast/clip_001/candidate_001.mp4", b"FAST-DIFFERENT-CONTENT")

    artifact_slow = storage.promote_video(
        "ep_slow/clip_001/candidate_001.mp4", clip_index=1, episode_id=episode_slow,
    )
    artifact_fast = storage.promote_video(
        "ep_fast/clip_001/candidate_001.mp4", clip_index=1, episode_id=episode_fast,
    )

    # Different destinations, no overwrite -- the real collision this
    # fix closes (pre-fix, both would have resolved to the identical
    # `clip_000001.mp4` destination).
    assert artifact_slow.canonical_path != artifact_fast.canonical_path
    assert artifact_slow.canonical_path.read_bytes() == b"SLOW-CONTENT"
    assert artifact_fast.canonical_path.read_bytes() == b"FAST-DIFFERENT-CONTENT"

    storage.verify_canonical_artifact(artifact_slow, kind="video")
    storage.verify_canonical_artifact(artifact_fast, kind="video")

    # Re-promoting the same (clip_index, episode_id) slot with genuinely
    # different content must conflict, not silently overwrite -- proving
    # the episode-scoped slot is a real, independent identity.
    _write_source(settings, "ep_slow/clip_001/candidate_002.mp4", b"YET-ANOTHER-CONTENT")
    try:
        storage.promote_video(
            "ep_slow/clip_001/candidate_002.mp4", clip_index=1, episode_id=episode_slow,
        )
        raise AssertionError("re-promoting different content to the same slot must conflict")
    except CanonicalStorageConflict:
        pass

    # Cleanup: discarding the fast Episode's artifact never touches the
    # slow Episode's, and vice versa.
    storage.discard_created_artifact(artifact_fast)
    assert not artifact_fast.canonical_path.exists()
    assert artifact_slow.canonical_path.exists()
    assert artifact_slow.canonical_path.read_bytes() == b"SLOW-CONTENT"


def test_canonical_promotion_without_episode_id_is_byte_identical_to_legacy_behavior(
    tmp_path: Path,
) -> None:
    """episode_id=None (every pre-H0D caller, and any already-promoted
    real Luca canonical artifact) must resolve to the exact legacy
    destination -- no relocation, no required metadata/behavior change
    for existing callers that have not opted in."""
    settings = _settings(tmp_path)
    storage = CanonicalStorage.from_settings(settings)

    _write_source(settings, "legacy/clip_001/candidate_001.mp4", b"LEGACY-CONTENT")

    artifact = storage.promote_video("legacy/clip_001/candidate_001.mp4", clip_index=1)

    assert artifact.canonical_path == (
        settings.resolved_canonical_video_root / "clip_000001.mp4"
    ).resolve()


def test_cross_project_and_cross_episode_canonical_collision_both_closed(
    tmp_path: Path,
) -> None:
    """Combined H0B + H0D proof: two different Projects (each with a
    storage_namespace, per H0B), each running an Episode with a Clip 1,
    resolve to fully independent canonical destinations -- Project
    isolation and Episode isolation compose correctly rather than one
    silently overriding the other."""
    import uuid
    from dataclasses import dataclass, field
    from typing import Any

    @dataclass
    class _FakeProject:
        settings_json: dict[str, Any] = field(default_factory=dict)

    settings = _settings(tmp_path)
    project_a = _FakeProject(settings_json={"storage_namespace": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"})
    project_b = _FakeProject(settings_json={"storage_namespace": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"})
    storage_a = CanonicalStorage.from_settings(settings, project=project_a)
    storage_b = CanonicalStorage.from_settings(settings, project=project_b)

    episode_x = uuid.UUID("33333333-3333-3333-3333-333333333333")
    episode_y = uuid.UUID("33333333-3333-3333-3333-333333333333")  # same episode_id, different Project

    _write_source(settings, "a/clip_001/candidate_001.mp4", b"PROJECT-A-CONTENT")
    _write_source(settings, "b/clip_001/candidate_001.mp4", b"PROJECT-B-CONTENT")

    artifact_a = storage_a.promote_video("a/clip_001/candidate_001.mp4", clip_index=1, episode_id=episode_x)
    artifact_b = storage_b.promote_video("b/clip_001/candidate_001.mp4", clip_index=1, episode_id=episode_y)

    assert artifact_a.canonical_path != artifact_b.canonical_path
    assert artifact_a.canonical_path.read_bytes() == b"PROJECT-A-CONTENT"
    assert artifact_b.canonical_path.read_bytes() == b"PROJECT-B-CONTENT"
