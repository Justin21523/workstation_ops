"""T2-H0B -- canonical storage isolation must be structural per Project,
not an optional per-call parameter that every caller has to remember to
pass. `CanonicalStorage`'s canonical filename is `clip_{clip_index:06d}
{suffix}` with NO Project component at all -- two different Projects'
Clip N previously collided in the exact same directory. Fixed via an
explicit, immutable, backend-assigned `storage_namespace` on
`Project.settings_json` (no migration): present -> genuinely isolated
storage; absent -> byte-identical to pre-fix shared-root behavior (so
every pre-existing Project, most importantly the real production
Project, keeps resolving to its existing correct locations without any
metadata write).

These tests go through the real `CanonicalStorage` production service
(construction via `from_settings`, real `promote_video`/
`resolve_candidate_artifact`/`verify_canonical_artifact`/
`discard_created_artifact`) -- not a reimplementation of its path logic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.main import create_app
from h3_studio.production.canonical_storage import CanonicalStorage, CanonicalStorageConflict


@dataclass
class _FakeProject:
    """Duck-types the one attribute CanonicalStorage.from_settings reads
    off a real `Project` ORM row (`settings_json`) -- avoids standing up a
    real database purely to prove path-resolution isolation, while still
    exercising the real production `CanonicalStorage` class end to end."""

    settings_json: dict[str, Any] = field(default_factory=dict)


def _settings(tmp_path: Path) -> AppSettings:
    return AppSettings(
        project_root=tmp_path / "project",
        comfyui_output_root=tmp_path / "comfyui-output",
        canonical_video_root=Path("videos/canonical"),
        canonical_latent_root=Path("latents/canonical"),
    )


def _write_source(settings: AppSettings, relative: str, content: bytes) -> None:
    source = settings.resolved_comfyui_output_root / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(content)


def test_project_without_storage_namespace_resolves_to_the_legacy_shared_root(
    tmp_path: Path,
) -> None:
    """A pre-existing Project with no `storage_namespace` (every Project
    that predates this fix, most importantly the real production Project)
    must resolve BYTE-IDENTICALLY to the old shared global root -- no
    file relocation, no required metadata write."""
    settings = _settings(tmp_path)
    legacy_project = _FakeProject(settings_json={})

    with_project = CanonicalStorage.from_settings(settings, project=legacy_project)
    without_project = CanonicalStorage.from_settings(settings)

    assert with_project.canonical_video_root == without_project.canonical_video_root
    assert with_project.canonical_video_root == settings.resolved_canonical_video_root
    assert with_project.canonical_latent_root == settings.resolved_canonical_latent_root


def test_new_projects_are_isolated_by_default_with_no_manual_override(
    tmp_path: Path,
) -> None:
    """The strongest proof: two Projects, each carrying only the
    storage_namespace a real Project-creation call would auto-provision
    (see api/routes/studio.py's create_project), resolve to DIFFERENT
    canonical roots -- with no manual project_root/storage_overrides
    supplied by this test."""
    settings = _settings(tmp_path)
    project_a = _FakeProject(settings_json={"storage_namespace": "11111111-1111-1111-1111-111111111111"})
    project_b = _FakeProject(settings_json={"storage_namespace": "22222222-2222-2222-2222-222222222222"})

    storage_a = CanonicalStorage.from_settings(settings, project=project_a)
    storage_b = CanonicalStorage.from_settings(settings, project=project_b)

    assert storage_a.canonical_video_root != storage_b.canonical_video_root
    assert storage_a.canonical_latent_root != storage_b.canonical_latent_root
    assert storage_a.canonical_video_root.is_relative_to(settings.resolved_canonical_video_root)
    assert storage_b.canonical_video_root.is_relative_to(settings.resolved_canonical_video_root)


def test_cross_project_same_clip_index_does_not_collide_through_real_promotion(
    tmp_path: Path,
) -> None:
    """The non-negotiable collision proof, through the real production
    service: two isolated Projects both promote a Clip 2 candidate video
    with DIFFERENT content. Promotion, lookup (verify), and cleanup
    (discard) must all resolve through the same project-aware authority
    and never see, overwrite, or delete the other Project's artifact."""
    settings = _settings(tmp_path)
    project_a = _FakeProject(settings_json={"storage_namespace": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"})
    project_b = _FakeProject(settings_json={"storage_namespace": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"})
    storage_a = CanonicalStorage.from_settings(settings, project=project_a)
    storage_b = CanonicalStorage.from_settings(settings, project=project_b)

    _write_source(settings, "project_a/clip_002/candidate_001.mp4", b"PROJECT-A-CLIP-2-CONTENT")
    _write_source(settings, "project_b/clip_002/candidate_001.mp4", b"PROJECT-B-CLIP-2-DIFFERENT-CONTENT")

    artifact_a = storage_a.promote_video("project_a/clip_002/candidate_001.mp4", clip_index=2)
    artifact_b = storage_b.promote_video("project_b/clip_002/candidate_001.mp4", clip_index=2)

    # Promotion: different destinations, no overwrite.
    assert artifact_a.canonical_path != artifact_b.canonical_path
    assert artifact_a.canonical_path.read_bytes() == b"PROJECT-A-CLIP-2-CONTENT"
    assert artifact_b.canonical_path.read_bytes() == b"PROJECT-B-CLIP-2-DIFFERENT-CONTENT"

    # Lookup/verify: each Project's own storage only ever verifies its own
    # artifact -- attempting to verify Project B's artifact through
    # Project A's storage must reject it as outside A's canonical root.
    storage_a.verify_canonical_artifact(artifact_a, kind="video")
    storage_b.verify_canonical_artifact(artifact_b, kind="video")
    try:
        storage_a.verify_canonical_artifact(artifact_b, kind="video")
        raise AssertionError("Project A's storage must not verify Project B's artifact")
    except Exception as exc:  # CanonicalStorageError, imported loosely to keep this readable
        assert "outside its configured root" in str(exc)

    # Re-promoting the SAME clip_index for Project B with genuinely
    # different content than what's on disk must conflict, not silently
    # overwrite -- proving the two projects' canonical slots are truly
    # independent, not merely path-cosmetically different.
    _write_source(settings, "project_b/clip_002/candidate_002.mp4", b"YET-ANOTHER-DIFFERENT-CONTENT")
    try:
        storage_b.promote_video("project_b/clip_002/candidate_002.mp4", clip_index=2)
        raise AssertionError("re-promoting different content to the same slot must conflict")
    except CanonicalStorageConflict:
        pass

    # Cleanup/discard: Project B's own artifact remains fully deletable
    # through its own storage, and Project A's artifact is completely
    # unaffected by any of Project B's operations above.
    assert artifact_a.canonical_path.read_bytes() == b"PROJECT-A-CLIP-2-CONTENT"
    storage_b.discard_created_artifact(artifact_b)
    assert not artifact_b.canonical_path.exists()
    assert artifact_a.canonical_path.exists()
    assert artifact_a.canonical_path.read_bytes() == b"PROJECT-A-CLIP-2-CONTENT"


def test_real_project_creation_route_provisions_distinct_storage_namespaces(
    settings: AppSettings, session: object
) -> None:
    """End-to-end, through the real HTTP route: creating a Project does
    NOT require the caller to supply any storage identity -- one is
    provisioned automatically, and two separately-created Projects never
    share one. ``session`` is unused directly -- depending on it creates
    the real DB schema (Base.metadata.create_all) the app's own engine
    then connects to, mirroring this suite's existing app+session
    pattern (see test_studio_api.py)."""

    async def _no_recovery(_app: object) -> None:
        return None

    app = create_app(settings, startup_recovery=_no_recovery)
    with TestClient(app) as client:
        first = client.post(
            "/api/v1/studio/projects",
            json={"name": "T2-H0B Project A", "slug": "t2-h0b-project-a"},
        )
        second = client.post(
            "/api/v1/studio/projects",
            json={"name": "T2-H0B Project B", "slug": "t2-h0b-project-b"},
        )

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    namespace_a = first.json()["settings"]["storage_namespace"]
    namespace_b = second.json()["settings"]["storage_namespace"]
    assert namespace_a and namespace_b
    assert namespace_a != namespace_b
    assert namespace_a == first.json()["id"]
