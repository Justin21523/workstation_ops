from __future__ import annotations

from pathlib import Path, PurePosixPath
from unittest.mock import AsyncMock

import pytest
from _valid_contract_fixture import valid_contract_kwargs
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Clip,
    Episode,
    Project,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceSlotKind,
    WorkflowMode,
)
from h3_studio.domain.invariants import resolve_continuation_source
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.types import (
    JobResult,
    JobState,
    OutputArtifact,
    PromptSubmission,
)
from h3_studio.production.candidate_approval import (
    CandidateApprovalObservation,
    approve_candidate,
)
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
    prepare_candidate_generation,
    queue_prepared_candidate_generation,
    submit_prepared_candidate_generation,
    sync_candidate_generation,
)
from h3_studio.production.candidate_review import reject_candidate
from h3_studio.production.canonical_storage import CanonicalStorage
from h3_studio.workflows.injector import (
    ReferenceInjection,
    WorkflowInjector,
)
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry

TEMPLATE_ROOT = Path("/mnt/c/ai_tools/comfyui/user/default/workflows/MiniMax_H3_Custom")


def _profile(
    project: Project,
    *,
    key: str,
    mode: WorkflowMode,
) -> WorkflowProfile:
    return WorkflowProfile(
        project=project,
        key=key,
        display_name=key,
        backend_key="comfyui.minimax_h3",
        mode=mode,
        version=1,
        capabilities_json={
            "supports_start": mode is WorkflowMode.START,
            "supports_continue": mode is WorkflowMode.CONTINUE,
            "supports_motion_context": mode is WorkflowMode.CONTINUE,
        },
    )


def _reference() -> ReferenceInjection:
    return ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE,
        slot_index=1,
        input_path="project/subject_v1.png",
    )


_PREVIOUS_ENDING = {
    "description": "The harbor is calm, evening light fading.",
    "environment_state": {"lighting": "fading evening light"},
    "evidence": {
        "rendered_video_sha256": "v" * 64,
        "final_frame_sha256": "f" * 64,
    },
}


def _request(
    *,
    clip: Clip,
    profile: WorkflowProfile,
    candidate_number: int,
    seed: int,
) -> CandidateGenerationRequest:
    # T2-H0C: production contract evaluation is unconditional now, and
    # this test uses a REAL `WorkflowInjector`/real templates (it's the
    # critical end-to-end integration test) -- so the submitted prompt
    # must be a real, legitimately-compiled one, not a hand-authored
    # literal, for T2-H0A's server-recompile parity check to pass.
    is_continue = profile.mode is WorkflowMode.CONTINUE
    kwargs = valid_contract_kwargs(
        purpose=f"advance Clip {clip.clip_index} Candidate {candidate_number}",
        workflow_role="CONTINUE" if is_continue else "START",
        previous_ending=_PREVIOUS_ENDING if is_continue else None,
    )
    return CandidateGenerationRequest(
        clip_id=clip.id,
        workflow_profile_id=profile.id,
        seed=seed,
        output_prefix=(
            f"projects/critical/video/clip_{clip.clip_index:03d}/candidate_{candidate_number:03d}"
        ),
        latent_prefix="projects/critical/latent/clip",
        references=(_reference(),),
        **kwargs,
    )


def _artifact(
    *,
    node_id: str,
    output_key: str,
    relative_path: str,
) -> OutputArtifact:
    relative = PurePosixPath(relative_path)
    parent = relative.parent

    return OutputArtifact(
        node_id=node_id,
        output_key=output_key,
        filename=relative.name,
        subfolder="" if parent == PurePosixPath(".") else parent.as_posix(),
        storage_type="output",
    )


def _success_result(
    *,
    prompt_id: str,
    video_node_id: str,
    latent_node_id: str,
    video_relative_path: str,
    latent_relative_path: str,
) -> JobResult:
    return JobResult(
        prompt_id=prompt_id,
        state=JobState.SUCCEEDED,
        artifacts=(
            _artifact(
                node_id=video_node_id,
                output_key="images",
                relative_path=video_relative_path,
            ),
            _artifact(
                node_id=latent_node_id,
                output_key="latents",
                relative_path=latent_relative_path,
            ),
        ),
    )


def _output_nodes(
    workflow_metadata: dict[str, object],
) -> tuple[str, str]:
    raw_nodes = workflow_metadata.get("output_nodes")
    assert isinstance(raw_nodes, dict)

    video_node = raw_nodes.get("video")
    latent_node = raw_nodes.get("latent")

    assert isinstance(video_node, str)
    assert isinstance(latent_node, str)

    return video_node, latent_node


def _write_output(
    output_root: Path,
    relative_path: str,
    payload: bytes,
) -> Path:
    relative = PurePosixPath(relative_path)
    target = output_root.joinpath(*relative.parts)

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)

    return target


@pytest.mark.asyncio
async def test_milestone_1g_critical_canonical_continuation_chain(
    session: Session,
    tmp_path: Path,
) -> None:
    """
    Complete Milestone 1G production backbone:

    Clip 1 Candidate 1
        -> render
        -> approve

    Clip 2 Candidate 1
        -> continue from canonical Clip 1
        -> render
        -> reject

    Clip 2 Candidate 2
        -> continue from canonical Clip 1
        -> render
        -> approve

    Clip 3 Candidate 1
        -> MUST load Clip 2 Candidate 2 canonical latent
        -> MUST NOT load rejected Clip 2 Candidate 1
        -> SAVE as Clip 3
    """

    assert TEMPLATE_ROOT.is_dir(), f"H3 workflow template root is unavailable: {TEMPLATE_ROOT}"

    comfyui_output = tmp_path / "comfyui-output"
    comfyui_output.mkdir()

    storage = CanonicalStorage(
        comfyui_output_root=comfyui_output,
        canonical_video_root=(tmp_path / "studio" / "videos" / "canonical"),
        canonical_latent_root=(tmp_path / "studio" / "latents" / "canonical"),
    )

    registry = ManifestRegistry.load_builtin()
    injector = WorkflowInjector(
        WorkflowTemplateLoader(TEMPLATE_ROOT),
        registry,
    )

    start_manifest = registry.get("h3_start_voicelock")
    continue_manifest = registry.get("h3_continue_voicelock_22_22")

    project = Project(
        name="Milestone 1G Critical Integration",
        slug="milestone-1g-critical-integration",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Critical Integration Episode",
    )

    start_profile = _profile(
        project,
        key="h3_start_voicelock",
        mode=WorkflowMode.START,
    )
    continue_profile = _profile(
        project,
        key="h3_continue_voicelock_22_22",
        mode=WorkflowMode.CONTINUE,
    )

    clip1 = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
    )

    session.add(project)
    session.flush()

    client = AsyncMock(spec=ComfyUIClient)

    # ------------------------------------------------------------------
    # Clip 1 Candidate 1: START -> render -> APPROVE.
    # ------------------------------------------------------------------

    prepared1 = prepare_candidate_generation(
        session,
        injector,
        _request(
            clip=clip1,
            profile=start_profile,
            candidate_number=1,
            seed=101,
        ),
    )

    assert prepared1.candidate.candidate_number == 1

    queue_prepared_candidate_generation(session, prepared1.candidate.id)

    start_save_node = str(start_manifest.nodes["save_latent"].node_id)
    assert prepared1.workflow.prompt[start_save_node]["inputs"]["clip_index"] == 1
    assert prepared1.workflow.metadata["previous_clip_index"] is None

    client.submit.return_value = PromptSubmission(
        prompt_id="prompt-clip1-c1",
        queue_number=1,
    )

    await submit_prepared_candidate_generation(
        session,
        client,
        prepared1,
    )

    clip1_video = "projects/critical/video/clip_001/candidate_001.mp4"
    clip1_latent = "projects/critical/latent/clip_00001.safetensors"

    video_node, latent_node = _output_nodes(prepared1.workflow.metadata)

    client.get_job.return_value = _success_result(
        prompt_id="prompt-clip1-c1",
        video_node_id=video_node,
        latent_node_id=latent_node,
        video_relative_path=clip1_video,
        latent_relative_path=clip1_latent,
    )

    await sync_candidate_generation(
        session,
        client,
        prepared1.render_job.id,
    )

    _write_output(
        comfyui_output,
        clip1_video,
        b"clip-1-candidate-1-video",
    )
    _write_output(
        comfyui_output,
        clip1_latent,
        b"clip-1-candidate-1-approved-latent",
    )

    approved1 = approve_candidate(
        session,
        storage,
        prepared1.candidate.id,
        observation=CandidateApprovalObservation(
            actual_ending_state={
                "story_state": {"goal": "continue from approved Clip 1"},
                "speaker_state": "S1 finished",
            },
            actual_first_speaker="S1",
            actual_last_speaker="S1",
        ),
    )

    assert approved1.status is CandidateStatus.APPROVED
    assert clip1.status is ClipStatus.ACCEPTED
    assert clip1.canonical_candidate_id == approved1.id
    assert episode.last_canonical_clip_id == clip1.id

    assert approved1.canonical_latent_path is not None

    clip1_canonical_latent = Path(approved1.canonical_latent_path)
    assert clip1_canonical_latent.is_file()
    assert clip1_canonical_latent.read_bytes() == (b"clip-1-candidate-1-approved-latent")

    # ------------------------------------------------------------------
    # Clip 2 Candidate 1: CONTINUE Clip 1 -> render -> REJECT.
    # ------------------------------------------------------------------

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip1,
    )
    session.add(clip2)
    session.commit()

    prepared2_c1 = prepare_candidate_generation(
        session,
        injector,
        _request(
            clip=clip2,
            profile=continue_profile,
            candidate_number=1,
            seed=201,
        ),
    )

    assert prepared2_c1.candidate.candidate_number == 1
    assert prepared2_c1.candidate.video_context == 22
    assert prepared2_c1.candidate.audio_context == 22

    queue_prepared_candidate_generation(session, prepared2_c1.candidate.id)

    continue_load_node = str(continue_manifest.nodes["load_latent"].node_id)
    continue_save_node = str(continue_manifest.nodes["save_latent"].node_id)

    runtime2_c1 = prepared2_c1.workflow.prompt

    assert runtime2_c1[continue_load_node]["inputs"]["latent_path"] == str(clip1_canonical_latent)
    assert runtime2_c1[continue_load_node]["inputs"]["clip_index"] == 1
    assert runtime2_c1[continue_save_node]["inputs"]["clip_index"] == 2

    client.submit.return_value = PromptSubmission(
        prompt_id="prompt-clip2-c1",
        queue_number=2,
    )

    await submit_prepared_candidate_generation(
        session,
        client,
        prepared2_c1,
    )

    clip2_c1_video = "projects/critical/video/clip_002/candidate_001.mp4"
    clip2_latent_slot = "projects/critical/latent/clip_00002.safetensors"

    video_node, latent_node = _output_nodes(prepared2_c1.workflow.metadata)

    client.get_job.return_value = _success_result(
        prompt_id="prompt-clip2-c1",
        video_node_id=video_node,
        latent_node_id=latent_node,
        video_relative_path=clip2_c1_video,
        latent_relative_path=clip2_latent_slot,
    )

    await sync_candidate_generation(
        session,
        client,
        prepared2_c1.render_job.id,
    )

    _write_output(
        comfyui_output,
        clip2_c1_video,
        b"clip-2-candidate-1-rejected-video",
    )

    fixed_clip2_latent = _write_output(
        comfyui_output,
        clip2_latent_slot,
        b"clip-2-candidate-1-rejected-latent",
    )

    rejected2_c1 = reject_candidate(
        session,
        prepared2_c1.candidate.id,
        reason="Milestone 1G intentional rejection",
        review_notes=("Candidate 1 must never become a continuation source."),
    )

    assert rejected2_c1.status is CandidateStatus.REJECTED
    assert clip2.status is ClipStatus.PROMPT_READY
    assert clip2.canonical_candidate_id is None
    assert rejected2_c1.canonical_video_path is None
    assert rejected2_c1.canonical_latent_path is None

    # ------------------------------------------------------------------
    # Clip 2 Candidate 2: reroll -> render -> APPROVE.
    # ------------------------------------------------------------------

    prepared2_c2 = prepare_candidate_generation(
        session,
        injector,
        _request(
            clip=clip2,
            profile=continue_profile,
            candidate_number=2,
            seed=202,
        ),
    )

    assert prepared2_c2.candidate.candidate_number == 2

    queue_prepared_candidate_generation(session, prepared2_c2.candidate.id)

    runtime2_c2 = prepared2_c2.workflow.prompt

    # Reroll still continues from canonical Clip 1, never Candidate 1.
    assert runtime2_c2[continue_load_node]["inputs"]["latent_path"] == str(clip1_canonical_latent)
    assert runtime2_c2[continue_load_node]["inputs"]["clip_index"] == 1
    assert runtime2_c2[continue_save_node]["inputs"]["clip_index"] == 2

    client.submit.return_value = PromptSubmission(
        prompt_id="prompt-clip2-c2",
        queue_number=3,
    )

    await submit_prepared_candidate_generation(
        session,
        client,
        prepared2_c2,
    )

    clip2_c2_video = "projects/critical/video/clip_002/candidate_002.mp4"

    video_node, latent_node = _output_nodes(prepared2_c2.workflow.metadata)

    client.get_job.return_value = _success_result(
        prompt_id="prompt-clip2-c2",
        video_node_id=video_node,
        latent_node_id=latent_node,
        video_relative_path=clip2_c2_video,
        latent_relative_path=clip2_latent_slot,
    )

    await sync_candidate_generation(
        session,
        client,
        prepared2_c2.render_job.id,
    )

    _write_output(
        comfyui_output,
        clip2_c2_video,
        b"clip-2-candidate-2-approved-video",
    )

    # H3 SaveLatent intentionally reuses Clip 2's indexed mutable slot.
    # Candidate 2 therefore overwrites Candidate 1's render-time latent.
    fixed_clip2_latent.write_bytes(b"clip-2-candidate-2-approved-latent")

    assert rejected2_c1.latent_path == prepared2_c2.candidate.latent_path == clip2_latent_slot

    approved2_c2 = approve_candidate(
        session,
        storage,
        prepared2_c2.candidate.id,
        observation=CandidateApprovalObservation(
            actual_ending_state={
                "story_state": {"goal": "continue from Candidate 2 only"},
                "speaker_state": "handoff complete",
            },
            actual_first_speaker="S1",
            actual_last_speaker="S2",
        ),
    )

    assert rejected2_c1.status is CandidateStatus.REJECTED
    assert rejected2_c1.canonical_latent_path is None

    assert approved2_c2.status is CandidateStatus.APPROVED
    assert clip2.status is ClipStatus.ACCEPTED
    assert clip2.canonical_candidate_id == approved2_c2.id
    assert clip2.canonical_candidate_id != rejected2_c1.id

    assert episode.last_canonical_clip_id == clip2.id

    assert approved2_c2.canonical_latent_path is not None

    clip2_canonical_latent = Path(approved2_c2.canonical_latent_path)

    assert clip2_canonical_latent.is_file()
    assert clip2_canonical_latent.read_bytes() == (b"clip-2-candidate-2-approved-latent")

    # Canonical copy must be detached from the mutable H3 render slot.
    assert clip2_canonical_latent != fixed_clip2_latent.resolve()

    # ------------------------------------------------------------------
    # Clip 3: MUST load approved Clip 2 Candidate 2 canonical state.
    # ------------------------------------------------------------------

    clip3 = Clip(
        episode=episode,
        clip_index=3,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip2,
    )
    session.add(clip3)
    session.commit()

    resolved_source = resolve_continuation_source(
        session,
        clip3,
    )

    assert resolved_source.id == approved2_c2.id
    assert resolved_source.id != rejected2_c1.id

    prepared3 = prepare_candidate_generation(
        session,
        injector,
        _request(
            clip=clip3,
            profile=continue_profile,
            candidate_number=1,
            seed=301,
        ),
    )

    assert prepared3.candidate.candidate_number == 1
    assert prepared3.candidate.status is CandidateStatus.PREPARED
    assert prepared3.candidate.video_context == 22
    assert prepared3.candidate.audio_context == 22

    runtime3 = prepared3.workflow.prompt

    # Critical Milestone 1G invariant:
    # LOAD = actual approved canonical Clip 2 Candidate 2.
    assert runtime3[continue_load_node]["inputs"]["latent_path"] == str(clip2_canonical_latent)
    assert runtime3[continue_load_node]["inputs"]["clip_index"] == 2

    # SAVE = current Clip 3.
    assert runtime3[continue_save_node]["inputs"]["clip_index"] == 3

    # Never use Candidate 1's mutable/rejected render slot as LOAD authority.
    assert runtime3[continue_load_node]["inputs"]["latent_path"] != str(
        fixed_clip2_latent.resolve()
    )

    assert rejected2_c1.canonical_latent_path is None
    assert clip2.canonical_candidate_id == approved2_c2.id
    assert episode.last_canonical_clip_id == clip2.id

    assert clip2.actual_ending_state_json["story_state"]["goal"] == "continue from Candidate 2 only"

    # Clip 3 is only prepared here; no fourth render should be submitted.
    assert client.submit.await_count == 3
    assert client.get_job.await_count == 3
