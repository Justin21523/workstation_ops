from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Candidate, Clip, Episode, Project, RenderJob
from h3_studio.db.session import create_database_engine, create_session_factory
from h3_studio.domain.enums import CandidateStatus, ClipStatus, RenderJobStatus
from h3_studio.integrations.comfyui.types import JobResult, JobState, PromptSubmission
from h3_studio.production.render_worker import (
    process_render_cycle,
    submit_queued_render_jobs,
    sync_active_render_jobs,
)


class FakeComfyClient:
    async def submit(self, _workflow: dict[str, object], *, client_id: str) -> PromptSubmission:
        return PromptSubmission(prompt_id=f"prompt-{client_id}", queue_number=1)


class SyncFakeComfyClient:
    def __init__(self) -> None:
        self.free_memory_calls = 0

    async def submit(self, _workflow: dict[str, object], *, client_id: str) -> PromptSubmission:
        return PromptSubmission(prompt_id=f"prompt-{client_id}", queue_number=1)

    async def get_job(self, prompt_id: str) -> JobResult:
        return JobResult(prompt_id=prompt_id, state=JobState.PENDING, queue_number=2)

    async def free_memory(self) -> None:
        self.free_memory_calls += 1


@pytest.mark.asyncio
async def test_worker_submits_one_queued_job_from_snapshot(tmp_path: Path) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'worker.db'}",
    )
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with factory() as session:
        project = Project(name="Worker", slug="worker")
        episode = Episode(project=project, episode_number=1, title="Episode")
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.QUEUED,
            final_prompt="safe",
            workflow_snapshot_json={"api_prompt": {"1": {"class_type": "Prompt"}}, "metadata": {}},
        )
        RenderJob(
            candidate=candidate,
            attempt_number=1,
            status=RenderJobStatus.QUEUED,
            backend_key="comfyui",
            render_authorized_at=datetime.now(UTC),
        )
        session.add(project)
        session.commit()
        candidate_id = candidate.id

    summary = await submit_queued_render_jobs(factory, FakeComfyClient())

    assert summary.scanned == 1
    assert summary.submitted == 1
    with factory() as session:
        saved = session.get(Candidate, candidate_id)
        assert saved is not None
        assert saved.status is CandidateStatus.GENERATING


@pytest.mark.asyncio
async def test_worker_ignores_prepared_candidate_until_explicit_render_authorization(
    tmp_path: Path,
) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'prepared-worker.db'}",
    )
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with factory() as session:
        project = Project(name="Prepared Worker", slug="prepared-worker")
        episode = Episode(project=project, episode_number=1, title="Episode")
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.PREPARED,
            final_prompt="safe",
            workflow_snapshot_json={"api_prompt": {}, "metadata": {}},
        )
        RenderJob(
            candidate=candidate,
            attempt_number=1,
            status=RenderJobStatus.CREATED,
            backend_key="comfyui",
        )
        session.add(project)
        session.commit()

    summary = await submit_queued_render_jobs(factory, FakeComfyClient())

    assert summary.scanned == 0
    assert summary.submitted == 0


@pytest.mark.asyncio
async def test_worker_syncs_active_job_without_approval(tmp_path: Path) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'sync-worker.db'}",
    )
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with factory() as session:
        project = Project(name="Sync Worker", slug="sync-worker")
        episode = Episode(project=project, episode_number=1, title="Episode")
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.GENERATING)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.GENERATING,
            final_prompt="safe",
            workflow_snapshot_json={"api_prompt": {}, "metadata": {}},
        )
        job = RenderJob(
            candidate=candidate,
            attempt_number=1,
            status=RenderJobStatus.SUBMITTED,
            backend_key="comfyui",
            external_job_id="prompt-1",
        )
        session.add(project)
        session.commit()
        job_id = job.id
        candidate_id = candidate.id

    summary = await sync_active_render_jobs(factory, SyncFakeComfyClient())

    assert summary.scanned == 1
    assert summary.synchronized == 1
    assert summary.failed == 0
    assert summary.items[0].result is not None
    with factory() as session:
        saved_job = session.get(RenderJob, job_id)
        saved_candidate = session.get(Candidate, candidate_id)
        assert saved_job is not None and saved_candidate is not None
        assert saved_job.status is RenderJobStatus.SUBMITTED
        assert saved_candidate.status is CandidateStatus.GENERATING


@pytest.mark.asyncio
async def test_process_cycle_submits_then_syncs_without_approval(tmp_path: Path) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'cycle-worker.db'}",
    )
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with factory() as session:
        project = Project(name="Cycle", slug="cycle")
        episode = Episode(project=project, episode_number=1, title="Episode")
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.QUEUED,
            final_prompt="safe",
            workflow_snapshot_json={"api_prompt": {}, "metadata": {}},
        )
        RenderJob(
            candidate=candidate,
            attempt_number=1,
            status=RenderJobStatus.QUEUED,
            backend_key="comfyui",
            render_authorized_at=datetime.now(UTC),
        )
        session.add(project)
        session.commit()
        candidate_id = candidate.id

    client = SyncFakeComfyClient()
    summary = await process_render_cycle(factory, client)

    assert summary.submission.submitted == 1
    assert summary.synchronization.scanned == 1
    assert summary.synchronization.synchronized == 1
    assert client.free_memory_calls == 1
    with factory() as session:
        saved = session.get(Candidate, candidate_id)
        assert saved is not None
        assert saved.status is CandidateStatus.GENERATING
