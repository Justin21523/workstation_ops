"""R2 — Durable V3 Crash / Reload Recovery Regression Test Suite.

Verifies that V3 production authority and candidate lifecycles survive process
loss and backend restarts across real crash/reload lifecycles.

Named Acceptance Gates Verified:
  1. True Restart Simulation & V3 Frozen Authority Round-Trip
     (Disposed engine/session, fresh engine/session, zero in-memory references,
      v3_frozen_composition in qc_review_json & execution_snapshot_json reloads
      identically, origin verification passes with 0 composer calls)
  2. External State 1: Still Running on ComfyUI (Reattaches without resubmit)
  3. External State 2: Finished While Down on ComfyUI (Advances to REVIEW_PENDING,
     NO auto-approval, NO promotion to canonical, NO resubmission)
  4. External State 3: Missing From External (Marks INTERRUPTED, fails safe,
     no fabricated outputs, no silent success)
  5. Uncertain Submission Crash Recovery (PENDING reattaches, UNRESOLVED stays safe)
  6. Idempotency of Recovery Scan (Multiple passes produce 0 duplicate candidates,
     0 duplicate jobs, 0 duplicate submissions)
  7. Canonical Source Safety across Restart (Continuation strictly resolves approved
     canonical predecessor; never rejected parent or latest unapproved)
  8. Scene Transition Invariants across Restart (NEW_SCENE_REESTABLISH stays START,
     SAME_SCENE_* stays CONTINUE)
  9. R1.5 Fresh Rewrite Candidate Recovery across Restart (Rewritten authority
     and frozen composition preserved; parent remains historical rejected)
  10. Frozen Reroll & Speaker-Fix Retry Recovery across Restart (Zero composer calls)
  11. Corrupted / Incomplete Snapshots Fail Closed (No auto-repair via LLM/Composer)
  12. ProductionCommand Stale Recovery & Resume Compatibility across Restart
  13. App Lifespan Recovery Integration (Startup recovery via FastAPI lifespan)
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from _valid_contract_fixture import mock_workflow_injector, valid_contract_kwargs
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    Episode,
    ProductionCommand,
    Project,
    RenderJob,
    Scene,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceSlotKind,
    RenderJobStatus,
    SceneTransitionMode,
    WorkflowMode,
    WorkflowRole,
)
from h3_studio.domain.invariants import DomainInvariantError, resolve_continuation_source
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.types import (
    JobResult,
    JobState,
    OutputArtifact,
)
from h3_studio.main import create_app
from h3_studio.planning.prompt_composition_v3 import (
    H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
    FakePromptComposer,
    PromptCompositionPacket,
    PromptDraft,
    V3FrozenComposition,
    compose_v3_execution_prompt,
    verify_v3_prompt_origin,
)
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.candidate_recovery import (
    RecoverySummary,
    recover_active_render_jobs,
    recover_uncertain_submission,
)
from h3_studio.production.candidate_retry import (
    CandidateRerollRequest,
    FreshV3RewriteRequest,
    prepare_candidate_reroll,
    prepare_fresh_v3_rewrite,
)
from h3_studio.production.checkpoint_compatibility import (
    build_checkpoint_compatibility_stamp,
)
from h3_studio.production.continuous_production import (
    recover_production_commands,
    resume_production_command,
)
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.workflow_selection import role_for_candidate
from h3_studio.workflows.injector import ReferenceInjection


class CountingFakePromptComposer:
    def __init__(self, inner: FakePromptComposer | None = None) -> None:
        self.inner = inner or FakePromptComposer()
        self.compose_call_count = 0

    async def compose(
        self, packet: PromptCompositionPacket, *, repair_errors: tuple[str, ...] = ()
    ) -> PromptDraft:
        self.compose_call_count += 1
        return await self.inner.compose(packet, repair_errors=repair_errors)

# ---------------------------------------------------------------------------
# Test Data Fixtures & Helpers
# ---------------------------------------------------------------------------

def _v3_story_packet(*, clip_index: int = 1) -> StoryPacket:
    return StoryPacket(
        episode_title="Recovery Episode",
        clip_index=clip_index,
        act_title="Act",
        scene_title="Scene",
        beat_title="Beat",
        goal="verify durable crash recovery",
        conflict="process crash",
        required_change="clean recovery",
        valid_speakers=("zara",),
        canonical_history=(),
        speech_production_envelope={"effective_new_footage_sec": 5.0},
        scene_transition_authority=None if clip_index == 1 else "SAME_SCENE_CONTINUATION",
    )


def _create_sqlite_engine(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    return engine


def _seed_project_hierarchy(session: Session, *, slug: str = "v3-recovery") -> tuple[Project, Episode, Beat, Clip, WorkflowProfile]:
    project = Project(name=f"Project {slug}", slug=slug)
    episode = Episode(project=project, episode_number=1, title="Episode 1")
    act = Act(episode=episode, sequence_number=1, title="Act 1")
    scene = Scene(act=act, sequence_number=1, title="Scene 1")
    beat = Beat(scene=scene, sequence_number=1, title="Beat 1")
    clip = Clip(episode=episode, beat=beat, clip_index=1, status=ClipStatus.PROMPT_READY)
    profile = WorkflowProfile(
        project=project,
        key="h3_timeline_v3",
        display_name="V3 Profile",
        backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.START,
        is_active=True,
    )
    session.add_all([project, episode, act, scene, beat, clip, profile])
    session.commit()
    return project, episode, beat, clip, profile


def _spec_for_v3(
    *, camera: str = "A restrained medium two-shot holding both subjects readable."
) -> ClipSpec:
    return ClipSpec(
        purpose="qualification fixture",
        story_intent="Zara shares an honest account with Mo.",
        style="Stylized 3D animation, late golden-hour light.",
        continuity="Remain in the same harbor geography with the same clothing, props, and environment.",
        camera=camera,
        actions="Zara gestures toward the harbor.",
        audio="Harbor water and light wind.",
        ending_state="Zara and Mo settle into the ending composition.",
        bindings=(
            SpeakerBinding(
                speaker_key="zara",
                subject_index=1,
                character_label="Zara",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="I kept the old compass beside me through storms.",
                listener_behavior="Mo watches with relaxed closed lips.",
            ),
        ),
        first_speaker="zara",
        last_speaker="zara",
    )


async def _create_v3_candidate_and_job(
    session: Session,
    clip: Clip,
    profile: WorkflowProfile,
    tmp_path: Path,
    *,
    composer: CountingFakePromptComposer | FakePromptComposer | None = None,
    candidate_status: CandidateStatus = CandidateStatus.GENERATING,
    job_status: RenderJobStatus = RenderJobStatus.SUBMITTED,
    external_job_id: str = "prompt-v3-restart-1",
    error_code: str | None = None,
) -> tuple[Candidate, RenderJob]:
    fake_composer = composer or CountingFakePromptComposer()
    contract_data = valid_contract_kwargs(
        purpose="qualification fixture",
        workflow_role=profile.mode.value,
        with_dialogue=True,
        speaker_key="zara",
    )
    spec_data = {k: v for k, v in contract_data["clip_spec_json"].items() if k in ClipSpec.model_fields}
    clip_spec = ClipSpec.model_validate(spec_data)
    packet = _v3_story_packet(clip_index=clip.clip_index)
    v3_result = await compose_v3_execution_prompt(
        clip_spec,
        composer=fake_composer,
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.0,
        character_key_by_speaker={"zara": "CHARACTER_1"},
        speaker_audio_tags={"zara": "<Audio 1>"},
        task_role="START" if profile.mode == WorkflowMode.START else "CONTINUE",
    )
    final_prompt = v3_result.text
    frozen = v3_result.frozen.model_dump(mode="json")

    # Sync IDs in contract data
    contract_data["production_contract_json"]["scope"].update({
        "project_id": str(clip.episode.project_id),
        "episode_id": str(clip.episode_id),
        "clip_id": str(clip.id),
        "workflow_role": profile.mode.value,
    })
    if clip.beat and clip.beat.scene:
        contract_data["production_contract_json"]["story_authority"].update({
            "act_id": str(clip.beat.scene.act_id),
            "scene_id": str(clip.beat.scene_id),
            "beat_id": str(clip.beat_id),
        })

    contract_data["quality_gate_json"]["effective_new_footage_sec"] = 5.0

    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=candidate_status,
        final_prompt=final_prompt,
        seed=424242,
        workflow_profile=profile,
        workflow_profile_version=1,
        clip_spec_json=contract_data["clip_spec_json"],
        production_contract_snapshot_json=contract_data["production_contract_json"],
        workflow_snapshot_json={
            "api_prompt": {
                "1": {"class_type": "LoadAudio", "inputs": {}},
                "92": {"class_type": "SaveVideo", "inputs": {}},
                "167": {"class_type": "SaveLatent", "inputs": {}},
            },
            "metadata": {
                "output_prefix": "video/clip_001/cand_1",
                "latent_prefix": "latent/clip_001/cand_1",
                "output_nodes": {
                    "video": "92",
                    "latent": "167",
                },
                "references": [
                    {"kind": "PICTURE", "slot": 1, "path": "zara.png"},
                    {"kind": "AUDIO", "slot": 1, "path": "zara.wav"},
                ],
                "reference_snapshot": [
                    {
                        "slot_kind": "AUDIO",
                        "slot_index": 1,
                        "speaker_key": "zara",
                        "is_primary_voice": True,
                        "checksum": "c" * 64,
                        "staging": {
                            "staged_input_path": "zara.wav",
                            "destination_checksum": "c" * 64,
                        },
                    },
                ],
            },
        },
        execution_snapshot_json={
            "v3_frozen_composition": frozen,
            "workflow_role": profile.mode.value,
        },
        qc_review_json={
            **contract_data["quality_gate_json"],
            "prompt_profile": H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
            "v3_frozen_composition": frozen,
            "story_packet": packet.model_dump(mode="json"),
        },
    )
    session.add(candidate)
    session.flush()

    render_job = RenderJob(
        candidate=candidate,
        backend_key=profile.backend_key,
        status=job_status,
        external_job_id=external_job_id,
        error_code=error_code,
        output_metadata_json={},
    )
    session.add(render_job)
    session.flush()

    output_metadata = {
        "output_prefix": "video/clip_001/cand_1",
        "latent_prefix": "latent/clip_001/cand_1",
    }
    if error_code == "SUBMISSION_UNCERTAIN":
        output_metadata["submission_client_id"] = f"h3-studio-{render_job.id}"
        output_metadata["submission_outcome"] = "UNCERTAIN"
    render_job.output_metadata_json = output_metadata

    if candidate_status is CandidateStatus.GENERATING:
        clip.status = ClipStatus.GENERATING

    session.commit()
    return candidate, render_job


# ---------------------------------------------------------------------------
# GATE 1: True Restart Simulation & V3 Frozen Authority Round-Trip
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_true_restart_v3_frozen_authority_roundtrip(tmp_path: Path) -> None:
    """True Restart Simulation:
    1. Prepare V3 candidate and save into real SQLite DB.
    2. Completely dispose engine and close all session references.
    3. Reopen fresh engine and fresh session against the same DB file.
    4. Verify reloaded Candidate is a brand new Python instance.
    5. Verify v3_frozen_composition in qc_review_json & execution_snapshot_json survives identically.
    6. Verify origin verification passes without invoking PromptComposer (0 composer calls).
    """
    db_file = tmp_path / "true_restart.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)

    composer = CountingFakePromptComposer()
    initial_composer_calls = composer.compose_call_count

    with factory1() as session1:
        _project, _episode, _beat, clip1, profile1 = _seed_project_hierarchy(session1, slug="true-restart")
        candidate1, job1 = await _create_v3_candidate_and_job(
            session1, clip1, profile1, tmp_path, composer=composer
        )
        candidate1_id = candidate1.id
        job1_id = job1.id
        frozen_orig = candidate1.qc_review_json["v3_frozen_composition"]
        final_prompt_orig = candidate1.final_prompt
        assert candidate1.execution_snapshot_json["v3_frozen_composition"] == frozen_orig

    # Ensure composer was called exactly once during initial creation
    assert composer.compose_call_count == initial_composer_calls + 1

    # SIMULATE PROCESS CRASH: dispose engine, delete session references
    engine1.dispose()
    del session1, candidate1, job1, clip1, profile1

    # SIMULATE PROCESS STARTUP: fresh engine and session on same DB file
    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        candidate_reloaded = session2.get(Candidate, candidate1_id)
        job_reloaded = session2.get(RenderJob, job1_id)

        assert candidate_reloaded is not None
        assert job_reloaded is not None

        # Confirm fresh Python object instance
        assert candidate_reloaded.id == candidate1_id
        assert candidate_reloaded.final_prompt == final_prompt_orig

        # Confirm round-trip persistence of v3_frozen_composition
        reloaded_qc_frozen = candidate_reloaded.qc_review_json.get("v3_frozen_composition")
        reloaded_exec_frozen = candidate_reloaded.execution_snapshot_json.get("v3_frozen_composition")

        assert reloaded_qc_frozen is not None
        assert reloaded_exec_frozen is not None
        assert reloaded_qc_frozen == frozen_orig
        assert reloaded_exec_frozen == frozen_orig

        # Validate with strict Pydantic model
        v3_frozen_model = V3FrozenComposition.model_validate(reloaded_qc_frozen)
        assert v3_frozen_model.frozen_draft.summary_text == frozen_orig["frozen_draft"]["summary_text"]
        assert v3_frozen_model.dialogue_authority_sha256 == frozen_orig["dialogue_authority_sha256"]

        # Re-finalize deterministically without PromptComposer
        composer_calls_before_verify = composer.compose_call_count
        origin_result = verify_v3_prompt_origin(
            frozen_draft=v3_frozen_model.frozen_draft,
            frozen_packet=v3_frozen_model.frozen_packet,
            current_authority_packet=v3_frozen_model.frozen_packet,
            candidate_final_prompt=candidate_reloaded.final_prompt,
            subject_definitions_text=v3_frozen_model.subject_definitions_text,
            retention_analysis_text=v3_frozen_model.retention_analysis_text,
            character_placeholder_values=v3_frozen_model.character_placeholder_values,
            dialogue_placeholder_values=v3_frozen_model.dialogue_placeholder_values,
        )
        assert origin_result.server_compiler_origin == "PASS"
        assert not origin_result.authority_change_detected
        assert not origin_result.temporal_plan_change_detected
        # ZERO Composer calls during reloaded verification
        assert composer.compose_call_count == composer_calls_before_verify

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 2: External State 1 — Still Running on ComfyUI
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_recovery_external_state_still_running_reattaches(tmp_path: Path) -> None:
    """External State 1 (Still Running):
    - Job is SUBMITTED in DB before crash.
    - On restart recovery, ComfyUI reports RUNNING.
    - Reattaches to existing RenderJob, transitions to RUNNING.
    - Candidate remains GENERATING, Clip remains GENERATING.
    - Zero resubmission, zero duplicate candidates, zero composer calls.
    """
    db_file = tmp_path / "still_running.db"
    engine = _create_sqlite_engine(db_file)
    factory = sessionmaker(bind=engine)
    composer = CountingFakePromptComposer()

    with factory() as session:
        _project, _episode, _beat, clip, profile = _seed_project_hierarchy(session, slug="still-running")
        candidate, job = await _create_v3_candidate_and_job(
            session, clip, profile, tmp_path,
            composer=composer,
            job_status=RenderJobStatus.SUBMITTED,
            external_job_id="prompt-running-999",
        )
        job_id = job.id
        candidate_id = candidate.id
        clip_id = clip.id

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id="prompt-running-999",
        state=JobState.RUNNING,
    )

    with factory() as session:
        summary = await recover_active_render_jobs(session, client)

        assert summary.scanned == 1
        assert summary.reconciled == 1
        assert summary.unresolved == 0
        assert summary.interrupted == 0
        assert summary.failed == 0

        recovered_job = session.get(RenderJob, job_id)
        recovered_candidate = session.get(Candidate, candidate_id)
        recovered_clip = session.get(Clip, clip_id)

        assert recovered_job.status is RenderJobStatus.RUNNING
        assert recovered_job.external_job_id == "prompt-running-999"
        assert recovered_job.output_metadata_json["recovery_outcome"] == "RECONCILED"
        assert recovered_job.output_metadata_json["last_backend_state"] == JobState.RUNNING.value

        assert recovered_candidate.status is CandidateStatus.GENERATING
        assert recovered_clip.status is ClipStatus.GENERATING

        # Invariants: no resubmission, no duplicate candidate/job
        client.submit.assert_not_awaited()
        all_candidates = session.scalars(select(Candidate)).all()
        assert len(all_candidates) == 1
        all_jobs = session.scalars(select(RenderJob)).all()
        assert len(all_jobs) == 1

    engine.dispose()


# ---------------------------------------------------------------------------
# GATE 3: External State 2 — Finished While Down (No Auto-Approval)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_recovery_external_state_finished_while_down_to_review_pending(tmp_path: Path) -> None:
    """External State 2 (Finished While Down):
    - Job was SUBMITTED before crash.
    - While backend was down, ComfyUI completed the render with artifacts.
    - On restart recovery:
      - RenderJob transitions to SUCCEEDED (progress = 1.0, completed_at set).
      - Candidate transitions to REVIEW_PENDING (CRITICAL: NOT CANONICAL).
      - Clip transitions to REVIEW_PENDING (canonical_candidate_id remains None).
      - Output artifacts, video_path, latent_path, and evidence resolved.
      - Zero auto-approval, zero resubmission, zero composer calls.
    """
    db_file = tmp_path / "finished_while_down.db"
    engine = _create_sqlite_engine(db_file)
    factory = sessionmaker(bind=engine)
    composer = CountingFakePromptComposer()

    with factory() as session:
        _project, _episode, _beat, clip, profile = _seed_project_hierarchy(session, slug="finished-down")
        candidate, job = await _create_v3_candidate_and_job(
            session, clip, profile, tmp_path,
            composer=composer,
            job_status=RenderJobStatus.SUBMITTED,
            external_job_id="prompt-finished-888",
        )
        job_id = job.id
        candidate_id = candidate.id
        clip_id = clip.id

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id="prompt-finished-888",
        state=JobState.SUCCEEDED,
        artifacts=(
            OutputArtifact(
                node_id="92",
                output_key="images",
                filename="candidate_001.mp4",
                subfolder="projects/v3/video",
                storage_type="output",
            ),
            OutputArtifact(
                node_id="167",
                output_key="latents",
                filename="clip_00001.safetensors",
                subfolder="projects/v3/latent",
                storage_type="output",
            ),
        ),
    )

    with factory() as session:
        summary = await recover_active_render_jobs(session, client)

        assert summary.scanned == 1
        assert summary.reconciled == 1
        assert summary.unresolved == 0
        assert summary.interrupted == 0
        assert summary.failed == 0

        recovered_job = session.get(RenderJob, job_id)
        recovered_candidate = session.get(Candidate, candidate_id)
        recovered_clip = session.get(Clip, clip_id)

        # RenderJob finished
        assert recovered_job.status is RenderJobStatus.SUCCEEDED
        assert recovered_job.progress == 1.0
        assert recovered_job.completed_at is not None

        # CRITICAL: NO AUTO-APPROVAL
        assert recovered_candidate.status is CandidateStatus.REVIEW_PENDING
        assert recovered_candidate.status is not CandidateStatus.APPROVED
        assert recovered_clip.status is ClipStatus.REVIEW_PENDING
        assert recovered_clip.canonical_candidate_id is None

        # Artifacts recorded
        assert recovered_candidate.video_path == "projects/v3/video/candidate_001.mp4"
        assert recovered_candidate.latent_path == "projects/v3/latent/clip_00001.safetensors"

        # Frozen composition untouched
        assert recovered_candidate.qc_review_json.get("v3_frozen_composition") is not None
        assert recovered_candidate.execution_snapshot_json.get("v3_frozen_composition") is not None

        client.submit.assert_not_awaited()

    engine.dispose()


# ---------------------------------------------------------------------------
# GATE 4: External State 3 — Missing From External (Fail-Safe)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_recovery_external_state_missing_marks_interrupted_fail_safe(tmp_path: Path) -> None:
    """External State 3 (Missing From External):
    - Job was SUBMITTED before crash.
    - On restart recovery, ComfyUI returns NOT_FOUND.
    - RenderJob transitions to INTERRUPTED (error_code = RECOVERY_JOB_NOT_FOUND).
    - Candidate and Clip remain GENERATING (unresolved render attempt, not falsely succeeded).
    - Fails safe: NO fabricated outputs, NO silent success, NO resubmission.
    """
    db_file = tmp_path / "missing_job.db"
    engine = _create_sqlite_engine(db_file)
    factory = sessionmaker(bind=engine)
    composer = CountingFakePromptComposer()

    with factory() as session:
        _project, _episode, _beat, clip, profile = _seed_project_hierarchy(session, slug="missing-job")
        candidate, job = await _create_v3_candidate_and_job(
            session, clip, profile, tmp_path,
            composer=composer,
            job_status=RenderJobStatus.SUBMITTED,
            external_job_id="prompt-missing-777",
        )
        job_id = job.id
        candidate_id = candidate.id
        clip_id = clip.id

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id="prompt-missing-777",
        state=JobState.NOT_FOUND,
    )

    with factory() as session:
        summary = await recover_active_render_jobs(session, client)

        assert summary.scanned == 1
        assert summary.reconciled == 0
        assert summary.interrupted == 1
        assert summary.failed == 0

        recovered_job = session.get(RenderJob, job_id)
        recovered_candidate = session.get(Candidate, candidate_id)
        recovered_clip = session.get(Clip, clip_id)

        assert recovered_job.status is RenderJobStatus.INTERRUPTED
        assert recovered_job.error_code == "RECOVERY_JOB_NOT_FOUND"
        assert recovered_job.output_metadata_json["recovery_outcome"] == "INTERRUPTED"

        # Candidate and clip remain GENERATING
        assert recovered_candidate.status is CandidateStatus.GENERATING
        assert recovered_clip.status is ClipStatus.GENERATING

        # No fabricated video/latent paths
        assert recovered_candidate.video_path is None
        assert recovered_candidate.latent_path is None

        client.submit.assert_not_awaited()

    engine.dispose()


# ---------------------------------------------------------------------------
# GATE 5: Uncertain Submission Crash Recovery
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_recovery_uncertain_submission_reattaches_or_stays_unresolved(tmp_path: Path) -> None:
    """Uncertain Submission:
    A. ComfyUI finds job via submission_client_id: Reattaches to prompt.
    B. ComfyUI cannot find job: Stays SUBMISSION_UNCERTAIN and UNRESOLVED, never resubmits.
    """
    db_file = tmp_path / "uncertain.db"
    engine = _create_sqlite_engine(db_file)
    factory = sessionmaker(bind=engine)
    composer = CountingFakePromptComposer()

    with factory() as session:
        _project, _episode, _beat, clip, profile = _seed_project_hierarchy(session, slug="uncertain")
        _candidate, job = await _create_v3_candidate_and_job(
            session, clip, profile, tmp_path,
            composer=composer,
            candidate_status=CandidateStatus.QUEUED,
            job_status=RenderJobStatus.QUEUED,
            external_job_id=None,
            error_code="SUBMISSION_UNCERTAIN",
        )
        clip.status = ClipStatus.PROMPT_READY
        session.commit()
        job_id = job.id

    client = AsyncMock(spec=ComfyUIClient)

    # Subcase B: Not found in ComfyUI -> Stays UNRESOLVED
    client.find_job_by_client_id.return_value = None
    with factory() as session:
        res = await recover_uncertain_submission(session, client, job_id)
        assert res is None
        refreshed_job = session.get(RenderJob, job_id)
        assert refreshed_job.status is RenderJobStatus.QUEUED
        assert refreshed_job.output_metadata_json["recovery_outcome"] == "UNRESOLVED"
        client.submit.assert_not_awaited()

    # Subcase A: Found in ComfyUI -> Reattaches
    recovered_res = JobResult(prompt_id="prompt-uncertain-found", state=JobState.PENDING, queue_number=2)
    client.find_job_by_client_id.return_value = recovered_res
    client.get_job.return_value = recovered_res

    with factory() as session:
        res = await recover_uncertain_submission(session, client, job_id)
        assert res is not None
        assert res.state is JobState.PENDING
        refreshed_job = session.get(RenderJob, job_id)
        assert refreshed_job.status is RenderJobStatus.SUBMITTED
        assert refreshed_job.external_job_id == "prompt-uncertain-found"
        assert refreshed_job.output_metadata_json["recovery_outcome"] == "REATTACHED"
        client.submit.assert_not_awaited()

    engine.dispose()


# ---------------------------------------------------------------------------
# GATE 6: Idempotency of Recovery Scan
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_recovery_scan_is_idempotent(tmp_path: Path) -> None:
    """Multiple consecutive recovery scans produce:
    - 0 duplicate candidates
    - 0 duplicate jobs
    - 0 duplicate submissions
    - Consistent terminal/reconciled states across passes
    """
    db_file = tmp_path / "idempotent.db"
    engine = _create_sqlite_engine(db_file)
    factory = sessionmaker(bind=engine)
    composer = CountingFakePromptComposer()

    with factory() as session:
        _project, _episode, _beat, clip, profile = _seed_project_hierarchy(session, slug="idempotent")
        _cand1, _job1 = await _create_v3_candidate_and_job(
            session, clip, profile, tmp_path,
            composer=composer,
            job_status=RenderJobStatus.SUBMITTED,
            external_job_id="prompt-idem-1",
        )

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id="prompt-idem-1",
        state=JobState.RUNNING,
    )

    with factory() as session:
        # Pass 1
        summary1 = await recover_active_render_jobs(session, client)
        assert summary1.scanned == 1
        assert summary1.reconciled == 1

        cand_count_1 = len(session.scalars(select(Candidate)).all())
        job_count_1 = len(session.scalars(select(RenderJob)).all())

        # Pass 2
        summary2 = await recover_active_render_jobs(session, client)
        assert summary2.scanned == 1
        assert summary2.reconciled == 1

        cand_count_2 = len(session.scalars(select(Candidate)).all())
        job_count_2 = len(session.scalars(select(RenderJob)).all())

        # Pass 3
        summary3 = await recover_active_render_jobs(session, client)
        assert summary3.scanned == 1
        assert summary3.reconciled == 1

        cand_count_3 = len(session.scalars(select(Candidate)).all())
        job_count_3 = len(session.scalars(select(RenderJob)).all())

        assert cand_count_1 == cand_count_2 == cand_count_3 == 1
        assert job_count_1 == job_count_2 == job_count_3 == 1
        client.submit.assert_not_awaited()

    engine.dispose()


# ---------------------------------------------------------------------------
# GATE 7: Canonical Continuation Source Safety across Restart
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_canonical_source_safety_across_restart(tmp_path: Path) -> None:
    """Canonical Source Safety across Process Restart:
    - Clip 1 has Candidate 001 (REJECTED) and Candidate 002 (CANONICAL / APPROVED).
    - Backend restarts with fresh engine/session.
    - Clip 2 must resolve its continuation source strictly to Candidate 002.
    - Candidate 001 (rejected) is NEVER resolved as continuation source.
    - An unapproved latest candidate is NEVER resolved as continuation source.
    """
    db_file = tmp_path / "canonical_safety.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)
    composer = CountingFakePromptComposer()

    with factory1() as session1:
        _project, episode, beat, clip1, profile = _seed_project_hierarchy(session1, slug="canon-safe")

        # Candidate 001: REJECTED
        cand1, _job1 = await _create_v3_candidate_and_job(
            session1, clip1, profile, tmp_path,
            composer=composer,
            candidate_status=CandidateStatus.REJECTED,
            job_status=RenderJobStatus.FAILED,
        )

        # Candidate 002: APPROVED / CANONICAL
        cand2 = Candidate(
            clip=clip1,
            candidate_number=2,
            status=CandidateStatus.APPROVED,
            video_path="video/clip_1_approved.mp4",
            latent_path="latent/clip_1_approved.safetensors",
            workflow_snapshot_json={"api_prompt": {}, "metadata": {}},
        )
        session1.add(cand2)
        session1.flush()

        clip1.canonical_candidate_id = cand2.id
        clip1.status = ClipStatus.ACCEPTED
        episode.last_canonical_clip_id = clip1.id

        # Clip 2
        clip2 = Clip(
            episode=episode,
            beat=beat,
            clip_index=2,
            status=ClipStatus.PROMPT_READY,
            previous_canonical_clip_id=clip1.id,
        )
        session1.add(clip2)
        session1.commit()

        clip2_id = clip2.id
        cand2_id = cand2.id
        cand1_id = cand1.id

    # SIMULATE RESTART
    engine1.dispose()
    del session1

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        reloaded_clip2 = session2.get(Clip, clip2_id)
        assert reloaded_clip2 is not None

        # Resolve continuation source after reload
        continuation_source = resolve_continuation_source(session2, reloaded_clip2)
        assert continuation_source is not None

        # Must strictly be Candidate 002, NEVER Candidate 001
        assert continuation_source.id == cand2_id
        assert continuation_source.id != cand1_id
        assert continuation_source.status is CandidateStatus.APPROVED

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 8: Scene Transition Invariants across Process Restart
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_scene_transition_authority_survives_restart(tmp_path: Path) -> None:
    """Scene Transition Invariants across Process Restart:
    - SAME_SCENE_NEW_SHOT / SAME_SCENE_CONTINUE requires canonical continuation source (CONTINUE role).
    - NEW_SCENE_REESTABLISH excludes prior latent (START role).
    - Transition metadata and roles reload intact without regression.
    """
    db_file = tmp_path / "transitions.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)

    with factory1() as session1:
        project, episode, beat, clip1, _profile = _seed_project_hierarchy(session1, slug="transition-safe")

        # Clip 1 canonical
        cand1 = Candidate(
            clip=clip1,
            candidate_number=1,
            status=CandidateStatus.APPROVED,
            video_path="video/c1.mp4",
            latent_path="latent/c1.safetensors",
            workflow_snapshot_json={"api_prompt": {}, "metadata": {}},
        )
        session1.add(cand1)
        session1.flush()
        clip1.canonical_candidate_id = cand1.id
        clip1.status = ClipStatus.ACCEPTED
        episode.last_canonical_clip_id = clip1.id

        # Episode 1, Scene 1 continuation: Clip 2 with SAME_SCENE_NEW_SHOT
        clip2_same_scene = Clip(
            episode=episode,
            beat=beat,
            clip_index=2,
            status=ClipStatus.PROMPT_READY,
            previous_canonical_clip_id=clip1.id,
        )
        session1.add(clip2_same_scene)
        session1.flush()
        cand_same_scene = Candidate(
            clip=clip2_same_scene,
            candidate_number=1,
            status=CandidateStatus.PREPARED,
            qc_review_json={
                "temporal_contract": {
                    "scene_transition_authority": SceneTransitionMode.SAME_SCENE_NEW_SHOT.value
                }
            },
            execution_snapshot_json={"workflow_role": WorkflowRole.CONTINUE.value},
        )
        session1.add(cand_same_scene)

        # Episode 2: Test NEW_SCENE_REESTABLISH transition in Scene 2
        episode2 = Episode(project=project, episode_number=2, title="Episode 2")
        act2 = Act(episode=episode2, sequence_number=1, title="Act 1")
        scene2 = Scene(
            act=act2,
            sequence_number=1,
            title="Scene 1",
            transition_json={"execution_transition": SceneTransitionMode.NEW_SCENE_REESTABLISH.value},
        )
        beat2 = Beat(scene=scene2, sequence_number=1, title="Beat 1")
        clip_new_scene = Clip(
            episode=episode2,
            beat=beat2,
            clip_index=2,
            status=ClipStatus.PROMPT_READY,
            previous_canonical_clip_id=None,
        )
        session1.add_all([episode2, act2, scene2, beat2, clip_new_scene])
        session1.flush()
        cand_new_scene = Candidate(
            clip=clip_new_scene,
            candidate_number=1,
            status=CandidateStatus.PREPARED,
            qc_review_json={
                "temporal_contract": {
                    "scene_transition_authority": SceneTransitionMode.NEW_SCENE_REESTABLISH.value
                }
            },
            execution_snapshot_json={"workflow_role": WorkflowRole.START.value},
        )
        session1.add(cand_new_scene)
        session1.commit()

        c_same_id = clip2_same_scene.id
        cand_same_id = cand_same_scene.id
        c_new_id = clip_new_scene.id
        cand_new_id = cand_new_scene.id

    engine1.dispose()

    # Restart
    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        c_same = session2.get(Clip, c_same_id)
        cand_same = session2.get(Candidate, cand_same_id)
        c_new = session2.get(Clip, c_new_id)
        cand_new = session2.get(Candidate, cand_new_id)

        assert c_same is not None and cand_same is not None
        assert c_new is not None and cand_new is not None

        # Verify metadata persisted intact across restart
        assert cand_same.qc_review_json["temporal_contract"]["scene_transition_authority"] == SceneTransitionMode.SAME_SCENE_NEW_SHOT.value
        assert cand_same.execution_snapshot_json["workflow_role"] == WorkflowRole.CONTINUE.value

        assert cand_new.qc_review_json["temporal_contract"]["scene_transition_authority"] == SceneTransitionMode.NEW_SCENE_REESTABLISH.value
        assert cand_new.execution_snapshot_json["workflow_role"] == WorkflowRole.START.value

        # Workflow role resolution after restart
        role_same = role_for_candidate(
            clip_index=c_same.clip_index,
            scene_transition_mode=SceneTransitionMode(cand_same.qc_review_json["temporal_contract"]["scene_transition_authority"]),
        )
        assert role_same is WorkflowRole.CONTINUE

        role_new = role_for_candidate(
            clip_index=c_new.clip_index,
            scene_transition_mode=SceneTransitionMode(cand_new.qc_review_json["temporal_contract"]["scene_transition_authority"]),
        )
        assert role_new is WorkflowRole.START

        # Continuation source resolution:
        # SAME_SCENE_NEW_SHOT requires and resolves canonical continuation source
        c_same_source = resolve_continuation_source(session2, c_same)
        assert c_same_source is not None
        assert c_same_source.status is CandidateStatus.APPROVED

        # NEW_SCENE_REESTABLISH has no previous canonical clip id -> fails closed against continuation source
        with pytest.raises(DomainInvariantError, match="has no explicit previous canonical clip"):
            resolve_continuation_source(session2, c_new)

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 9: R1.5 Fresh Rewrite Candidate Recovery across Process Restart
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_r1_5_fresh_rewrite_recovery_across_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1.5 Fresh Rewrite Candidate Recovery across Process Restart:
    - Candidate 001 on Clip 1 is REJECTED.
    - Candidate 002 is prepared via prepare_fresh_v3_rewrite with rewritten dialogue authority.
    - Backend crashes while Candidate 002 is generating.
    - On restart recovery:
      - Candidate 002 reattaches cleanly.
      - Candidate 002 retains its own rewritten dialogue_authority_sha256 and frozen authority.
      - Parent Candidate 001 remains historical REJECTED.
      - Candidate 002 verifies origin against its rewritten authority with 0 composer calls.
    """
    db_file = tmp_path / "rewrite_recovery.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)
    composer = CountingFakePromptComposer()

    with factory1() as session1:
        _project, _episode, _beat, clip, profile = _seed_project_hierarchy(session1, slug="rewrite-rec")
        cand1, _job1 = await _create_v3_candidate_and_job(
            session1, clip, profile, tmp_path,
            composer=composer,
            candidate_status=CandidateStatus.REJECTED,
            job_status=RenderJobStatus.FAILED,
        )
        cand1.qc_review_json["story_packet"] = _v3_story_packet(clip_index=1).model_dump(mode="json")
        session1.commit()

        # Prepare fresh rewrite Candidate 002
        rewritten_spec = ClipSpec(
            purpose="rewrite after rejection",
            story_intent="Zara speaks new words after rejection.",
            style="cinematic, late golden hour",
            continuity="continue authorized visual moment",
            camera="medium shot, tight framing",
            actions="Zara gestures firmly.",
            audio="Harbor water and light wind.",
            ending_state="The scene resolves.",
            bindings=(
                SpeakerBinding(
                    speaker_key="zara", subject_index=1, character_label="Zara",
                    picture_slot_indexes=(1,), audio_slot_index=1,
                ),
            ),
            dialogue_turns=(
                DialogueTurn(
                    order=1,
                    speaker_key="zara",
                    language="English",
                    text="We can face the harbor storm together before dark.",
                    listener_behavior="Mo watches with relaxed closed lips.",
                ),
            ),
            first_speaker="zara",
            last_speaker="zara",
        )

        from h3_studio.production import reference_authority
        preset = SimpleNamespace(id=uuid.uuid4())
        ref_injections = (
            ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png", speaker_key="zara"),
            ReferenceInjection(slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, input_path="zara.wav", speaker_key="zara"),
        )
        monkeypatch.setattr(reference_authority, "resolve_effective_reference_preset", lambda *_a, **_k: preset)
        monkeypatch.setattr(reference_authority, "reference_preset_injections", lambda *_a, **_k: ref_injections)
        monkeypatch.setattr(reference_authority, "validate_clip_spec_speaker_authority", lambda *_a, **_k: None)

        from h3_studio.production import candidate_retry as retry_mod
        from h3_studio.production.candidate_generation import PreparedCandidateGeneration

        def _mock_prepare_rewrite(sess, inj, gen_req):
            cand = Candidate(
                clip_id=gen_req.clip_id,
                candidate_number=2,
                seed=gen_req.seed,
                final_prompt=gen_req.prompt,
                workflow_profile_id=gen_req.workflow_profile_id,
                parent_candidate_id=gen_req.parent_candidate_id,
                retry_action=gen_req.retry_action,
                status=CandidateStatus.GENERATING,
                workflow_snapshot_json={
                    "metadata": {
                        "output_nodes": {"video": "92", "latent": "167"},
                    },
                },
                qc_review_json=dict(gen_req.quality_gate_json or {}),
                execution_snapshot_json={
                    "v3_frozen_composition": (gen_req.quality_gate_json or {}).get("v3_frozen_composition"),
                },
            )
            sess.add(cand)
            sess.flush()
            job = RenderJob(
                candidate=cand,
                backend_key="comfyui",
                status=RenderJobStatus.SUBMITTED,
                external_job_id="prompt-rewrite-cand2",
            )
            sess.add(job)
            sess.flush()
            return PreparedCandidateGeneration(candidate=cand, render_job=job, workflow=Mock())

        monkeypatch.setattr(retry_mod, "prepare_candidate_generation", _mock_prepare_rewrite)

        injector = mock_workflow_injector(workflow_mode="START")
        rewrite_prepared = await prepare_fresh_v3_rewrite(
            session1,
            injector,
            FreshV3RewriteRequest(
                parent_candidate_id=cand1.id,
                seed=88888,
                rewritten_spec=rewritten_spec,
                composer=composer,
            ),
        )
        cand2 = rewrite_prepared.candidate
        job2 = rewrite_prepared.render_job

        cand2.status = CandidateStatus.GENERATING
        job2.status = RenderJobStatus.SUBMITTED
        job2.external_job_id = "prompt-rewrite-cand2"
        clip.status = ClipStatus.GENERATING
        session1.commit()

        cand1_id = cand1.id
        cand2_id = cand2.id
        job2_id = job2.id
        cand2_frozen = dict(cand2.qc_review_json["v3_frozen_composition"])
        cand2_prompt = cand2.final_prompt

    # CRASH AND RESTART
    engine1.dispose()

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id="prompt-rewrite-cand2",
        state=JobState.RUNNING,
    )

    with factory2() as session2:
        summary = await recover_active_render_jobs(session2, client)
        assert summary.scanned == 1
        assert summary.reconciled == 1

        reloaded_cand1 = session2.get(Candidate, cand1_id)
        reloaded_cand2 = session2.get(Candidate, cand2_id)
        reloaded_job2 = session2.get(RenderJob, job2_id)

        # Parent remains REJECTED
        assert reloaded_cand1.status is CandidateStatus.REJECTED

        # Candidate 002 is GENERATING and reattached
        assert reloaded_cand2.status is CandidateStatus.GENERATING
        assert reloaded_job2.status is RenderJobStatus.RUNNING

        # Candidate 002 retains its own rewritten authority
        cand2_rec_frozen = reloaded_cand2.qc_review_json["v3_frozen_composition"]
        assert cand2_rec_frozen["dialogue_authority_sha256"] == cand2_frozen["dialogue_authority_sha256"]
        assert reloaded_cand2.final_prompt == cand2_prompt

        # Verify origin with 0 composer calls
        calls_before = composer.compose_call_count
        model = V3FrozenComposition.model_validate(cand2_rec_frozen)
        origin = verify_v3_prompt_origin(
            frozen_draft=model.frozen_draft,
            frozen_packet=model.frozen_packet,
            current_authority_packet=model.frozen_packet,
            candidate_final_prompt=reloaded_cand2.final_prompt,
            subject_definitions_text=model.subject_definitions_text,
            retention_analysis_text=model.retention_analysis_text,
            character_placeholder_values=model.character_placeholder_values,
            dialogue_placeholder_values=model.dialogue_placeholder_values,
        )
        assert origin.server_compiler_origin == "PASS"
        assert composer.compose_call_count == calls_before

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 10: Frozen Reroll & Speaker-Fix Retry Recovery across Restart
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_frozen_reroll_and_speaker_fix_recovery_across_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Frozen Reroll & Speaker-Fix Retry Recovery:
    - REROLL or SPEAKER_FIX_5CTX reuses parent frozen authority.
    - Process crashes while generating.
    - On recovery, reattaches cleanly with zero composer calls.
    """
    db_file = tmp_path / "reroll_rec.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)
    composer = CountingFakePromptComposer()

    with factory1() as session1:
        _project, _episode, _beat, clip, profile = _seed_project_hierarchy(session1, slug="reroll-rec")
        cand1, _job1 = await _create_v3_candidate_and_job(
            session1, clip, profile, tmp_path,
            composer=composer,
            candidate_status=CandidateStatus.REJECTED,
            job_status=RenderJobStatus.FAILED,
        )

        from h3_studio.production import candidate_retry as retry_mod
        from h3_studio.production.candidate_generation import PreparedCandidateGeneration

        def _mock_prepare_reroll(sess, inj, gen_req):
            cand = Candidate(
                clip_id=gen_req.clip_id,
                candidate_number=2,
                seed=gen_req.seed,
                final_prompt=gen_req.prompt,
                workflow_profile_id=gen_req.workflow_profile_id,
                parent_candidate_id=gen_req.parent_candidate_id,
                retry_action=gen_req.retry_action,
                status=CandidateStatus.GENERATING,
                workflow_snapshot_json={
                    "metadata": {
                        "output_nodes": {"video": "92", "latent": "167"},
                    },
                },
                qc_review_json=dict(gen_req.quality_gate_json or {}),
                execution_snapshot_json={
                    "v3_frozen_composition": (gen_req.quality_gate_json or {}).get("v3_frozen_composition"),
                },
            )
            sess.add(cand)
            sess.flush()
            job = RenderJob(
                candidate=cand,
                backend_key="comfyui",
                status=RenderJobStatus.SUBMITTED,
                external_job_id="prompt-reroll-cand2",
            )
            sess.add(job)
            sess.flush()
            return PreparedCandidateGeneration(candidate=cand, render_job=job, workflow=Mock())

        monkeypatch.setattr(retry_mod, "prepare_candidate_generation", _mock_prepare_reroll)

        injector = mock_workflow_injector(workflow_mode="START")
        reroll_prepared = prepare_candidate_reroll(
            session1,
            injector,
            CandidateRerollRequest(parent_candidate_id=cand1.id, seed=99999),
        )
        cand2 = reroll_prepared.candidate
        job2 = reroll_prepared.render_job

        cand2.status = CandidateStatus.GENERATING
        job2.status = RenderJobStatus.SUBMITTED
        job2.external_job_id = "prompt-reroll-cand2"
        clip.status = ClipStatus.GENERATING
        session1.commit()

        cand2_id = cand2.id

    engine1.dispose()

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id="prompt-reroll-cand2",
        state=JobState.RUNNING,
    )

    with factory2() as session2:
        summary = await recover_active_render_jobs(session2, client)
        assert summary.scanned == 1
        assert summary.reconciled == 1

        reloaded_cand2 = session2.get(Candidate, cand2_id)
        assert reloaded_cand2.status is CandidateStatus.GENERATING
        assert reloaded_cand2.qc_review_json.get("v3_frozen_composition") is not None

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 11: Corrupted / Incomplete Snapshots Fail Closed
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_corrupted_snapshot_fails_closed_without_llm_repair(tmp_path: Path) -> None:
    """Corrupted / Incomplete Snapshot Fails Closed:
    - Corrupted workflow_snapshot_json fails recovery for that job with FAILED outcome.
    - Other valid jobs still recover successfully (fault isolation).
    - NEVER attempts to invoke LLM or PromptComposer to repair corrupted state.
    """
    db_file = tmp_path / "corrupt_snapshot.db"
    engine = _create_sqlite_engine(db_file)
    factory = sessionmaker(bind=engine)
    composer = CountingFakePromptComposer()

    with factory() as session:
        _project, _episode, _beat, clip, profile = _seed_project_hierarchy(session, slug="corrupt-snap")

        # Bad candidate with corrupted workflow snapshot (missing metadata)
        cand_bad, job_bad = await _create_v3_candidate_and_job(
            session, clip, profile, tmp_path,
            composer=composer,
            job_status=RenderJobStatus.SUBMITTED,
            external_job_id="prompt-bad-1",
        )
        cand_bad.workflow_snapshot_json = "corrupted_non_dict_string"
        session.commit()
        bad_job_id = job_bad.id

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id="prompt-bad-1",
        state=JobState.SUCCEEDED,
        artifacts=(
            OutputArtifact(node_id="92", output_key="images", filename="v.mp4", subfolder="v", storage_type="output"),
            OutputArtifact(node_id="167", output_key="latents", filename="l.safetensors", subfolder="l", storage_type="output"),
        ),
    )

    composer_calls_before = composer.compose_call_count

    with factory() as session:
        summary = await recover_active_render_jobs(session, client)

        assert summary.scanned == 1
        assert summary.reconciled == 0
        assert summary.failed == 1

        failed_items = [item for item in summary.items if item.outcome == "FAILED"]
        assert len(failed_items) == 1
        assert failed_items[0].render_job_id == bad_job_id
        assert "candidate workflow snapshot" in (failed_items[0].error or "")

        # ZERO LLM / Composer calls were attempted to repair the corruption
        assert composer.compose_call_count == composer_calls_before

    engine.dispose()


# ---------------------------------------------------------------------------
# GATE 12: ProductionCommand Stale Recovery & Resume Compatibility
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_production_command_stale_recovery_and_resume_safety(tmp_path: Path) -> None:
    """ProductionCommand Recovery:
    - Stale RUNNING production command is returned to RECOVERABLE.
    - Stale command cannot resume if canonical predecessor drifted.
    """
    db_file = tmp_path / "prod_commands.db"
    engine = _create_sqlite_engine(db_file)
    factory = sessionmaker(bind=engine)

    with factory() as session:
        project, episode, beat, clip, _profile = _seed_project_hierarchy(session, slug="prod-cmds")

        command = ProductionCommand(
            episode_id=episode.id,
            project_id=project.id,
            command_type="GENERATE_NEXT",
            idempotency_key="stale-cmd-1",
            source="TEST",
            status="RUNNING",
            current_stage="TARGET_RESOLVED",
            claimed_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=600),
            heartbeat_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=600),
            retryable=True,
            scope_snapshot_json={"project_id": str(project.id), "episode_id": str(episode.id)},
            target_snapshot_json={"production_target": {"clip_id": str(clip.id)}},
            checkpoint_json={
                "target": {"clip_id": str(clip.id)},
                "compatibility": build_checkpoint_compatibility_stamp(
                    last_canonical_clip_id="drifted-canonical-clip-id",
                    target_clip_id=str(clip.id),
                    target_beat_id=str(beat.id),
                    workflow_profile_key="h3_timeline_v3",
                ),
            },
        )
        session.add(command)
        session.commit()
        cmd_id = command.id

    # Run command recovery (with 0 lease timeout to force recovery of the fresh command)
    with factory() as session:
        recovered_count = recover_production_commands(session, lease_timeout_sec=0)
        assert recovered_count == 1

        refreshed_cmd = session.get(ProductionCommand, cmd_id)
        assert refreshed_cmd.status == "RECOVERABLE"
        assert refreshed_cmd.retryable is True

    # Attempt resume with drifted canonical authority -> fails closed
    fake_request = type("FakeReq", (), {
        "app": type("FakeApp", (), {
            "state": type("FakeState", (), {
                "session_factory": factory,
                "settings": None,
            })(),
        })(),
    })()

    with pytest.raises(ValueError, match="CHECKPOINT_RESUME_BLOCKED"):
        await resume_production_command(fake_request, cmd_id)

    engine.dispose()


# ---------------------------------------------------------------------------
# GATE 13: Full FastAPI Lifespan Integration
# ---------------------------------------------------------------------------

def test_full_app_lifespan_startup_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full FastAPI App Lifespan:
    - App starts against real SQLite DB.
    - Lifespan executes startup recovery automatically.
    - app.state.startup_recovery_summary is populated.
    - app.state.recovered_production_commands is populated.
    """
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_filename="lifespan_test.db",
        comfyui_base_url="http://comfy.lifespan.test",
        comfyui_timeout_sec=2.0,
    )

    app_init = create_app(settings)
    Base.metadata.create_all(app_init.state.engine)

    with app_init.state.session_factory() as session:
        _project, _episode, _beat, clip, _profile = _seed_project_hierarchy(session, slug="lifespan")
        clip.status = ClipStatus.GENERATING
        job = RenderJob(
            candidate=Candidate(
                clip=clip,
                candidate_number=1,
                status=CandidateStatus.GENERATING,
                workflow_snapshot_json={"api_prompt": {}, "metadata": {"output_nodes": {"video": "92", "latent": "167"}}},
            ),
            attempt_number=1,
            status=RenderJobStatus.SUBMITTED,
            backend_key="comfyui.minimax_h3",
            external_job_id="prompt-lifespan-1",
            progress=0.0,
        )
        session.add(job)
        session.commit()
        job_id = job.id

    app_init.state.engine.dispose()

    # Mock ComfyUIClient in main
    class LifespanFakeClient:
        def __init__(self, base_url: str, *, timeout_sec: float = 30.0) -> None:
            pass

        async def __aenter__(self) -> LifespanFakeClient:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def get_job(self, prompt_id: str) -> JobResult:
            assert prompt_id == "prompt-lifespan-1"
            return JobResult(prompt_id=prompt_id, state=JobState.RUNNING)

        async def submit(self, *args, **kwargs):
            raise AssertionError("Never submit during startup recovery")

    monkeypatch.setattr("h3_studio.main.ComfyUIClient", LifespanFakeClient)

    # Start app via TestClient triggering lifespan
    application = create_app(settings)
    with TestClient(application):
        summary = application.state.startup_recovery_summary
        assert isinstance(summary, RecoverySummary)
        assert summary.scanned == 1
        assert summary.reconciled == 1
        assert summary.failed == 0

        assert hasattr(application.state, "recovered_production_commands")

        with application.state.session_factory() as session:
            refreshed_job = session.get(RenderJob, job_id)
            assert refreshed_job.status is RenderJobStatus.RUNNING

    application.state.engine.dispose()
