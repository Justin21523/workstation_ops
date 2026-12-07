from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Candidate, Clip, Episode, Project, RenderJob
from h3_studio.domain.enums import CandidateStatus, ClipStatus, RenderJobStatus
from h3_studio.integrations.comfyui.types import JobResult, JobState
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


def test_lifespan_runs_injected_startup_recovery(
    tmp_path: Path,
) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_filename="injected.db",
    )

    expected = RecoverySummary(
        scanned=3,
        reconciled=2,
        unresolved=1,
        interrupted=0,
        failed=0,
        items=(),
    )

    calls: list[FastAPI] = []

    async def startup_recovery(
        application: FastAPI,
    ) -> RecoverySummary:
        calls.append(application)
        return expected

    application = create_app(
        settings,
        startup_recovery=startup_recovery,
    )

    with TestClient(application):
        assert application.state.startup_recovery_summary == expected

    assert calls == [application]
    application.state.engine.dispose()


def test_default_startup_recovery_handles_empty_database_without_comfyui_request(
    tmp_path: Path,
) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_filename="empty.db",
        comfyui_base_url="http://127.0.0.1:1",
        comfyui_timeout_sec=0.1,
    )

    application = create_app(settings)
    Base.metadata.create_all(application.state.engine)

    # With zero eligible RenderJobs, startup recovery must complete without
    # issuing any request to the deliberately unreachable ComfyUI address.
    with TestClient(application):
        summary = application.state.startup_recovery_summary

        assert summary.scanned == 0
        assert summary.reconciled == 0
        assert summary.unresolved == 0
        assert summary.interrupted == 0
        assert summary.failed == 0
        assert summary.items == ()

    application.state.engine.dispose()


def test_backend_restart_reattaches_existing_submitted_prompt(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_filename="restart-recovery.db",
        comfyui_base_url="http://comfy.restart.test",
        comfyui_timeout_sec=2.5,
    )

    # Simulate the first backend process having already submitted a job.
    original_application = create_app(settings)
    Base.metadata.create_all(original_application.state.engine)

    with original_application.state.session_factory() as session:
        project = Project(
            name="Restart Recovery",
            slug="restart-recovery",
        )
        episode = Episode(
            project=project,
            episode_number=1,
            title="Episode",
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
            external_job_id="prompt-survives-restart",
            progress=0.0,
        )

        session.add(project)
        session.commit()

        render_job_id = render_job.id
        candidate_id = candidate.id
        clip_id = clip.id

    # The first application disappears, just as it would after a process crash.
    original_application.state.engine.dispose()

    requested_prompt_ids: list[str] = []
    submitted_workflows: list[object] = []
    constructed_clients: list[tuple[str, float]] = []

    class FakeComfyUIClient:
        def __init__(
            self,
            base_url: str,
            *,
            timeout_sec: float = 30.0,
        ) -> None:
            constructed_clients.append((base_url, timeout_sec))

        async def __aenter__(self) -> FakeComfyUIClient:
            return self

        async def __aexit__(
            self,
            *_exc_info: object,
        ) -> None:
            return None

        async def get_job(
            self,
            prompt_id: str,
        ) -> JobResult:
            requested_prompt_ids.append(prompt_id)

            assert prompt_id == "prompt-survives-restart"

            return JobResult(
                prompt_id=prompt_id,
                state=JobState.RUNNING,
            )

        async def submit(
            self,
            workflow: object,
            **_kwargs: object,
        ) -> None:
            submitted_workflows.append(workflow)
            raise AssertionError("startup recovery must never resubmit the workflow")

    monkeypatch.setattr(
        "h3_studio.main.ComfyUIClient",
        FakeComfyUIClient,
    )

    # Simulate a brand-new backend process opening the same persistent DB.
    restarted_application = create_app(settings)

    with TestClient(restarted_application):
        summary = restarted_application.state.startup_recovery_summary

        assert summary.scanned == 1
        assert summary.reconciled == 1
        assert summary.unresolved == 0
        assert summary.interrupted == 0
        assert summary.failed == 0

        with restarted_application.state.session_factory() as session:
            recovered_job = session.get(
                RenderJob,
                render_job_id,
            )
            recovered_candidate = session.get(
                Candidate,
                candidate_id,
            )
            recovered_clip = session.get(
                Clip,
                clip_id,
            )

            assert recovered_job is not None
            assert recovered_candidate is not None
            assert recovered_clip is not None

            # Recovery must continue the exact original external job.
            assert recovered_job.external_job_id == ("prompt-survives-restart")
            assert recovered_job.status is RenderJobStatus.RUNNING
            assert recovered_job.started_at is not None

            assert (
                recovered_job.output_metadata_json["last_backend_state"] == JobState.RUNNING.value
            )

            assert recovered_job.output_metadata_json["recovery_outcome"] == "RECONCILED"

            # Candidate/Clip identity and lifecycle remain intact.
            assert recovered_candidate.status is CandidateStatus.GENERATING
            assert recovered_clip.status is ClipStatus.GENERATING

    assert constructed_clients == [("http://comfy.restart.test", 2.5)]
    assert requested_prompt_ids == ["prompt-survives-restart"]

    # Most important crash-safety invariant:
    # restart recovery never creates another ComfyUI submission.
    assert submitted_workflows == []

    restarted_application.state.engine.dispose()
