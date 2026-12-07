from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

from _valid_contract_fixture import (
    mock_workflow_injector,
    valid_contract_kwargs,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import select

from h3_studio.api.routes import review_retry
from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    RenderJob,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    RenderJobStatus,
    RetryAction,
    WorkflowMode,
)
from h3_studio.integrations.comfyui.errors import (
    ComfyUISubmissionRejected,
    ComfyUITimeout,
)
from h3_studio.integrations.comfyui.types import (
    PromptSubmission,
)
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import (
    RecoverySummary,
)


class FakeComfyUIClient:
    def __init__(
        self,
        *,
        submission: PromptSubmission | None = None,
        error: Exception | None = None,
    ) -> None:
        self.submission = submission
        self.error = error
        self.submit_calls = 0

    async def __aenter__(
        self,
    ) -> FakeComfyUIClient:
        return self

    async def __aexit__(
        self,
        *_exc_info: object,
    ) -> None:
        return None

    async def submit(
        self,
        _prompt: dict[str, object],
        *,
        client_id: str | None = None,
    ) -> PromptSubmission:
        assert client_id is not None

        self.submit_calls += 1

        if self.error is not None:
            raise self.error

        assert self.submission is not None

        return self.submission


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
    database_path = tmp_path / "review-reroll.db"

    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=(f"sqlite:///{database_path}"),
        comfyui_base_url="http://comfy.test",
        workflow_template_root=(tmp_path / "workflow-templates"),
    )

    application = create_app(
        settings,
        startup_recovery=_no_startup_recovery,
    )

    Base.metadata.create_all(application.state.engine)

    return application


def _seed_reroll_parent(
    application: FastAPI,
    tmp_path: Path,
) -> dict[str, object]:
    canonical_latent = tmp_path / "clip_00001.safetensors"

    canonical_latent.write_bytes(b"approved-canonical-latent")

    with application.state.session_factory() as session:
        project = Project(
            name="Reroll API",
            slug="reroll-api",
        )

        episode = Episode(
            project=project,
            episode_number=1,
            title="Reroll API Episode",
        )

        clip1 = Clip(
            episode=episode,
            clip_index=1,
            status=ClipStatus.ACCEPTED,
        )

        canonical = Candidate(
            clip=clip1,
            candidate_number=1,
            status=CandidateStatus.APPROVED,
            canonical_latent_path=str(canonical_latent),
        )

        clip1.canonical_candidate = canonical

        clip2 = Clip(
            episode=episode,
            clip_index=2,
            status=ClipStatus.PROMPT_READY,
            previous_canonical_clip=clip1,
        )

        profile = WorkflowProfile(
            project=project,
            key="h3_continue_voicelock_22_22",
            display_name="Continue 22/22",
            backend_key="comfyui.minimax_h3",
            mode=WorkflowMode.CONTINUE,
            version=1,
            capabilities_json={
                "supports_start": False,
                "supports_continue": True,
                "supports_motion_context": True,
            },
        )

        # T2-H0C: production contract evaluation is unconditional now, so
        # the reroll under test must inherit real, legitimately-passing
        # evidence from the parent (mirroring what
        # `production_contract_input_from_parent`/
        # `quality_gate_json_from_parent` now carry forward).
        parent_kwargs = valid_contract_kwargs(
            purpose="same reroll intent", workflow_role="CONTINUE",
            previous_ending={
                "description": "The harbor is calm, evening light fading.",
                "environment_state": {"lighting": "fading evening light"},
                "evidence": {
                    "rendered_video_sha256": "v" * 64,
                    "final_frame_sha256": "f" * 64,
                },
            },
        )

        parent = Candidate(
            clip=clip2,
            candidate_number=1,
            status=CandidateStatus.REJECTED,
            final_prompt=parent_kwargs["prompt"],
            seed=1001,
            workflow_profile=profile,
            workflow_profile_version=1,
            clip_spec_json=parent_kwargs["clip_spec_json"],
            production_contract_snapshot_json=parent_kwargs["production_contract_json"],
            qc_review_json=parent_kwargs["quality_gate_json"],
            workflow_snapshot_json={
                "api_prompt": {},
                "metadata": {
                    "profile_key": profile.key,
                    "workflow_mode": "CONTINUE",
                    "clip_index": 2,
                    "previous_clip_index": 1,
                    "video_context": 22,
                    "audio_context": 22,
                    "references": [
                        {
                            "kind": "PICTURE",
                            "slot": 1,
                            "path": ("projects/reroll-api/subject.png"),
                        },
                    ],
                },
            },
            video_context=22,
            audio_context=22,
            prompt_master_version="pm-v1",
            manual_override_json={
                "lock": "preserve",
            },
            rejection_reason="Bad motion",
        )

        episode.current_clip = clip2
        episode.last_canonical_clip = clip1

        session.add(project)
        session.commit()

        return {
            "parent_id": parent.id,
            "parent_prompt": parent.final_prompt,
            "clip2_id": clip2.id,
            "canonical_id": canonical.id,
            "canonical_latent": canonical_latent,
        }


def _mock_injector(
    canonical_latent: Path,
) -> Mock:
    return mock_workflow_injector(
        workflow_mode="CONTINUE", video_context=22, audio_context=22,
    )


def _install_runtime_mocks(
    monkeypatch: MonkeyPatch,
    *,
    injector: Mock,
    fake_client: FakeComfyUIClient,
    seed: int = 2002,
) -> None:
    monkeypatch.setattr(
        review_retry,
        "_workflow_injector",
        lambda _settings: injector,
    )

    monkeypatch.setattr(
        review_retry,
        "_new_reroll_seed",
        lambda _parent_seed: seed,
    )

    monkeypatch.setattr(
        review_retry,
        "ComfyUIClient",
        lambda *_args, **_kwargs: fake_client,
    )


def test_reroll_api_prepares_and_submits_new_candidate(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_reroll_parent(
        application,
        tmp_path,
    )

    canonical_latent = ids["canonical_latent"]

    assert isinstance(
        canonical_latent,
        Path,
    )

    injector = _mock_injector(canonical_latent)

    fake_client = FakeComfyUIClient(
        submission=PromptSubmission(
            prompt_id="reroll-prompt-002",
            queue_number=4,
        )
    )

    _install_runtime_mocks(
        monkeypatch,
        injector=injector,
        fake_client=fake_client,
    )

    parent_id = ids["parent_id"]

    with TestClient(application) as client:
        response = client.post(f"/api/v1/review/candidates/{parent_id}/reroll")

    assert response.status_code == 202

    body = response.json()

    assert body["parent_candidate_id"] == str(parent_id)

    assert body["candidate_number"] == 2
    assert body["seed"] == 2002
    assert body["retry_action"] == "REROLL"

    assert body["candidate_status"] == "GENERATING"

    assert body["clip_status"] == "GENERATING"

    assert body["render_job_status"] == "SUBMITTED"

    assert body["external_job_id"] == "reroll-prompt-002"

    assert body["canonical_candidate_id"] is None

    assert fake_client.submit_calls == 1

    build_request = injector.build.call_args.args[0]

    assert build_request.seed == 2002

    assert build_request.prompt == ids["parent_prompt"]

    assert build_request.previous_canonical_latent == canonical_latent

    with application.state.session_factory() as session:
        reroll = session.scalar(
            select(Candidate).where(
                Candidate.clip_id == ids["clip2_id"],
                Candidate.candidate_number == 2,
            )
        )

        assert reroll is not None

        assert reroll.parent_candidate_id == parent_id

        assert reroll.retry_action is RetryAction.REROLL

        assert reroll.seed == 2002

        assert reroll.status is CandidateStatus.GENERATING

        assert reroll.clip.canonical_candidate_id is None

        parent = session.get(
            Candidate,
            parent_id,
        )

        assert parent is not None
        assert parent.status is CandidateStatus.REJECTED

        assert parent.canonical_video_path is None
        assert parent.canonical_latent_path is None


def test_reroll_api_rejects_nonterminal_parent(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_reroll_parent(
        application,
        tmp_path,
    )

    parent_id = ids["parent_id"]

    with application.state.session_factory() as session:
        parent = session.get(
            Candidate,
            parent_id,
        )

        assert parent is not None

        parent.status = CandidateStatus.REVIEW_PENDING

        parent.clip.status = ClipStatus.REVIEW_PENDING

        session.commit()

    canonical_latent = ids["canonical_latent"]

    assert isinstance(
        canonical_latent,
        Path,
    )

    fake_client = FakeComfyUIClient(
        submission=PromptSubmission(
            prompt_id="should-not-submit",
            queue_number=1,
        )
    )

    _install_runtime_mocks(
        monkeypatch,
        injector=_mock_injector(canonical_latent),
        fake_client=fake_client,
    )

    with TestClient(application) as client:
        response = client.post(f"/api/v1/review/candidates/{parent_id}/reroll")

    assert response.status_code == 409

    assert "must be REJECTED or FAILED" in response.json()["detail"]

    assert fake_client.submit_calls == 0

    with application.state.session_factory() as session:
        candidates = session.scalars(
            select(Candidate).where(Candidate.clip_id == ids["clip2_id"])
        ).all()

        assert len(candidates) == 1


def test_reroll_api_persists_explicit_submission_failure(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_reroll_parent(
        application,
        tmp_path,
    )

    canonical_latent = ids["canonical_latent"]

    assert isinstance(
        canonical_latent,
        Path,
    )

    fake_client = FakeComfyUIClient(
        error=ComfyUISubmissionRejected(
            400,
            ("138",),
        )
    )

    _install_runtime_mocks(
        monkeypatch,
        injector=_mock_injector(canonical_latent),
        fake_client=fake_client,
    )

    with TestClient(application) as client:
        response = client.post(f"/api/v1/review/candidates/{ids['parent_id']}/reroll")

    assert response.status_code == 502

    with application.state.session_factory() as session:
        reroll = session.scalar(
            select(Candidate).where(
                Candidate.clip_id == ids["clip2_id"],
                Candidate.candidate_number == 2,
            )
        )

        assert reroll is not None

        assert reroll.status is CandidateStatus.FAILED

        assert reroll.retry_action is RetryAction.REROLL

        assert reroll.clip.status is ClipStatus.PROMPT_READY

        assert reroll.clip.canonical_candidate_id is None

        render_job = session.scalar(select(RenderJob).where(RenderJob.candidate_id == reroll.id))

        assert render_job is not None

        assert render_job.status is RenderJobStatus.FAILED

        assert render_job.error_code == "SUBMISSION_REJECTED"


def test_reroll_api_preserves_uncertain_submission_for_recovery(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_reroll_parent(
        application,
        tmp_path,
    )

    canonical_latent = ids["canonical_latent"]

    assert isinstance(
        canonical_latent,
        Path,
    )

    fake_client = FakeComfyUIClient(error=ComfyUITimeout("simulated timeout"))

    _install_runtime_mocks(
        monkeypatch,
        injector=_mock_injector(canonical_latent),
        fake_client=fake_client,
    )

    with TestClient(application) as client:
        response = client.post(f"/api/v1/review/candidates/{ids['parent_id']}/reroll")

    assert response.status_code == 503

    with application.state.session_factory() as session:
        reroll = session.scalar(
            select(Candidate).where(
                Candidate.clip_id == ids["clip2_id"],
                Candidate.candidate_number == 2,
            )
        )

        assert reroll is not None

        assert reroll.status is CandidateStatus.QUEUED

        assert reroll.retry_action is RetryAction.REROLL

        assert reroll.clip.status is ClipStatus.PROMPT_READY

        assert reroll.clip.canonical_candidate_id is None

        render_job = session.scalar(select(RenderJob).where(RenderJob.candidate_id == reroll.id))

        assert render_job is not None

        assert render_job.status is RenderJobStatus.QUEUED

        assert render_job.error_code == "SUBMISSION_UNCERTAIN"

        metadata = dict(render_job.output_metadata_json)

        assert metadata["submission_outcome"] == "UNCERTAIN"
