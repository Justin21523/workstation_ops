from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from h3_studio.api.routes import review_render
from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    RenderJob,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    RenderJobStatus,
)
from h3_studio.integrations.comfyui.errors import (
    ComfyUITimeout,
)
from h3_studio.integrations.comfyui.types import (
    JobResult,
    JobState,
    OutputArtifact,
)
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import (
    RecoverySummary,
)


class FakeComfyUIClient:
    def __init__(
        self,
        result: JobResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.get_job_calls = 0

    async def __aenter__(
        self,
    ) -> FakeComfyUIClient:
        return self

    async def __aexit__(
        self,
        *_exc_info: object,
    ) -> None:
        return None

    async def get_job(
        self,
        _prompt_id: str,
    ) -> JobResult:
        self.get_job_calls += 1

        if self.error is not None:
            raise self.error

        assert self.result is not None

        return self.result


async def _no_startup_recovery(
    _application: FastAPI,
) -> RecoverySummary:
    return RecoverySummary(
        scanned=0,
        reconciled=0,
        unresolved=0,
        interrupted=0,
        failed=0,
        items=(),
    )


def _make_app(
    tmp_path: Path,
) -> FastAPI:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=(f"sqlite:///{tmp_path / 'render-sync.db'}"),
        comfyui_base_url="http://comfy.test",
    )

    application = create_app(
        settings,
        startup_recovery=_no_startup_recovery,
    )

    Base.metadata.create_all(application.state.engine)

    return application


def _seed_active_render(
    application: FastAPI,
) -> dict[str, object]:
    with application.state.session_factory() as session:
        project = Project(
            name="Render Sync",
            slug="render-sync",
        )

        episode = Episode(
            project=project,
            episode_number=1,
            title="Sync Episode",
        )

        clip = Clip(
            episode=episode,
            clip_index=1,
            status=ClipStatus.GENERATING,
        )

        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.GENERATING,
            final_prompt="sync this render",
            seed=1234,
            workflow_snapshot_json={
                "api_prompt": {},
                "metadata": {
                    "output_nodes": {
                        "video": "92",
                        "latent": "167",
                    },
                },
            },
        )

        render_job = RenderJob(
            candidate=candidate,
            attempt_number=1,
            status=RenderJobStatus.SUBMITTED,
            backend_key="comfyui.minimax_h3",
            external_job_id="sync-prompt-001",
            progress=0.0,
            queued_at=datetime.now(UTC),
            submitted_at=datetime.now(UTC),
        )

        episode.current_clip = clip

        session.add(project)
        session.commit()

        return {
            "clip_id": clip.id,
            "candidate_id": candidate.id,
            "render_job_id": render_job.id,
        }


def _install_fake_client(
    monkeypatch: MonkeyPatch,
    fake_client: FakeComfyUIClient,
) -> None:
    monkeypatch.setattr(
        review_render,
        "ComfyUIClient",
        lambda *_args, **_kwargs: fake_client,
    )


def test_render_sync_moves_submitted_job_to_running(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_active_render(application)

    fake_client = FakeComfyUIClient(
        JobResult(
            prompt_id="sync-prompt-001",
            state=JobState.RUNNING,
        )
    )

    _install_fake_client(
        monkeypatch,
        fake_client,
    )

    with TestClient(application) as client:
        response = client.post(f"/api/v1/review/render-jobs/{ids['render_job_id']}/sync")

    assert response.status_code == 200

    body = response.json()

    assert body["backend_state"] == "RUNNING"
    assert body["render_job_status"] == "RUNNING"

    assert body["candidate_status"] == "GENERATING"

    assert body["clip_status"] == "GENERATING"
    assert body["terminal"] is False

    assert fake_client.get_job_calls == 1

    with application.state.session_factory() as session:
        render_job = session.get(
            RenderJob,
            ids["render_job_id"],
        )

        assert render_job is not None
        assert render_job.status is RenderJobStatus.RUNNING

        assert render_job.started_at is not None


def test_render_sync_promotes_success_to_review_pending(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_active_render(application)

    fake_client = FakeComfyUIClient(
        JobResult(
            prompt_id="sync-prompt-001",
            state=JobState.SUCCEEDED,
            artifacts=(
                OutputArtifact(
                    node_id="92",
                    output_key="images",
                    filename="candidate_001.mp4",
                    subfolder=("projects/render-sync/video/clip_001"),
                    storage_type="output",
                ),
                OutputArtifact(
                    node_id="167",
                    output_key="latents",
                    filename=("clip_00001.safetensors"),
                    subfolder=("projects/render-sync/latent"),
                    storage_type="output",
                ),
            ),
        )
    )

    _install_fake_client(
        monkeypatch,
        fake_client,
    )

    with TestClient(application) as client:
        response = client.post(f"/api/v1/review/render-jobs/{ids['render_job_id']}/sync")

    assert response.status_code == 200

    body = response.json()

    assert body["backend_state"] == "SUCCEEDED"

    assert body["render_job_status"] == "SUCCEEDED"

    assert body["candidate_status"] == "REVIEW_PENDING"

    assert body["clip_status"] == "REVIEW_PENDING"

    assert body["progress"] == 1.0
    assert body["terminal"] is True

    with application.state.session_factory() as session:
        candidate = session.get(
            Candidate,
            ids["candidate_id"],
        )

        render_job = session.get(
            RenderJob,
            ids["render_job_id"],
        )

        clip = session.get(
            Clip,
            ids["clip_id"],
        )

        assert candidate is not None
        assert render_job is not None
        assert clip is not None

        assert candidate.status is CandidateStatus.REVIEW_PENDING

        assert render_job.status is RenderJobStatus.SUCCEEDED

        assert clip.status is ClipStatus.REVIEW_PENDING

        assert candidate.video_path == ("projects/render-sync/video/clip_001/candidate_001.mp4")

        assert candidate.latent_path == ("projects/render-sync/latent/clip_00001.safetensors")

        assert clip.canonical_candidate_id is None
        assert candidate.canonical_video_path is None
        assert candidate.canonical_latent_path is None


def test_render_sync_persists_failed_backend_result(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_active_render(application)

    fake_client = FakeComfyUIClient(
        JobResult(
            prompt_id="sync-prompt-001",
            state=JobState.FAILED,
            error_summary="render exploded",
        )
    )

    _install_fake_client(
        monkeypatch,
        fake_client,
    )

    with TestClient(application) as client:
        response = client.post(f"/api/v1/review/render-jobs/{ids['render_job_id']}/sync")

    assert response.status_code == 200

    body = response.json()

    assert body["backend_state"] == "FAILED"
    assert body["render_job_status"] == "FAILED"
    assert body["candidate_status"] == "FAILED"

    assert body["clip_status"] == "PROMPT_READY"

    assert body["error_code"] == "COMFYUI_RENDER_FAILED"

    assert body["terminal"] is True

    with application.state.session_factory() as session:
        render_job = session.get(
            RenderJob,
            ids["render_job_id"],
        )

        candidate = session.get(
            Candidate,
            ids["candidate_id"],
        )

        clip = session.get(
            Clip,
            ids["clip_id"],
        )

        assert render_job is not None
        assert candidate is not None
        assert clip is not None

        assert render_job.status is RenderJobStatus.FAILED

        assert candidate.status is CandidateStatus.FAILED

        assert clip.status is ClipStatus.PROMPT_READY

        assert clip.canonical_candidate_id is None


def test_terminal_render_sync_is_idempotent_without_comfyui(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_active_render(application)

    with application.state.session_factory() as session:
        render_job = session.get(
            RenderJob,
            ids["render_job_id"],
        )

        assert render_job is not None

        candidate = render_job.candidate
        clip = candidate.clip

        render_job.status = RenderJobStatus.SUCCEEDED

        render_job.progress = 1.0

        render_job.completed_at = datetime.now(UTC)

        render_job.output_metadata_json = {"last_backend_state": (JobState.SUCCEEDED.value)}

        candidate.status = CandidateStatus.REVIEW_PENDING

        clip.status = ClipStatus.REVIEW_PENDING

        session.commit()

    def _must_not_create_client(
        *_args: object,
        **_kwargs: object,
    ) -> object:
        raise AssertionError("terminal sync must not contact ComfyUI")

    monkeypatch.setattr(
        review_render,
        "ComfyUIClient",
        _must_not_create_client,
    )

    with TestClient(application) as client:
        first = client.post(f"/api/v1/review/render-jobs/{ids['render_job_id']}/sync")

        second = client.post(f"/api/v1/review/render-jobs/{ids['render_job_id']}/sync")

    assert first.status_code == 200
    assert second.status_code == 200

    assert first.json()["backend_state"] == "SUCCEEDED"

    assert second.json()["backend_state"] == "SUCCEEDED"

    assert first.json()["terminal"] is True
    assert second.json()["terminal"] is True


def test_render_sync_maps_comfyui_timeout_to_503(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_active_render(application)

    fake_client = FakeComfyUIClient(error=ComfyUITimeout("simulated sync timeout"))

    _install_fake_client(
        monkeypatch,
        fake_client,
    )

    with TestClient(application) as client:
        response = client.post(f"/api/v1/review/render-jobs/{ids['render_job_id']}/sync")

    assert response.status_code == 503

    assert response.json()["detail"] == ("ComfyUI render synchronization is unavailable")

    with application.state.session_factory() as session:
        render_job = session.get(
            RenderJob,
            ids["render_job_id"],
        )

        candidate = session.get(
            Candidate,
            ids["candidate_id"],
        )

        clip = session.get(
            Clip,
            ids["clip_id"],
        )

        assert render_job is not None
        assert candidate is not None
        assert clip is not None

        assert render_job.status is RenderJobStatus.SUBMITTED

        assert candidate.status is CandidateStatus.GENERATING

        assert clip.status is ClipStatus.GENERATING


def test_uncertain_submission_requires_recovery_not_sync(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_active_render(application)

    with application.state.session_factory() as session:
        render_job = session.get(
            RenderJob,
            ids["render_job_id"],
        )

        assert render_job is not None

        render_job.status = RenderJobStatus.QUEUED

        render_job.external_job_id = None

        render_job.error_code = "SUBMISSION_UNCERTAIN"

        render_job.error_message = "submission outcome unknown"

        render_job.candidate.status = CandidateStatus.QUEUED

        render_job.candidate.clip.status = ClipStatus.PROMPT_READY

        session.commit()

    def _must_not_create_client(
        *_args: object,
        **_kwargs: object,
    ) -> object:
        raise AssertionError("uncertain submission must use recovery")

    monkeypatch.setattr(
        review_render,
        "ComfyUIClient",
        _must_not_create_client,
    )

    with TestClient(application) as client:
        response = client.post(f"/api/v1/review/render-jobs/{ids['render_job_id']}/sync")

    assert response.status_code == 409

    assert response.json()["detail"] == (
        "render job submission outcome is uncertain; recovery is required"
    )
