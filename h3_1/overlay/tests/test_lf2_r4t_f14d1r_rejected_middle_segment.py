"""LF2-R4T-F14-D1R -- real rejected-middle-segment end-to-end test.

D1's acceptance report argued the rejected-middle-segment invariants
(current_segment_index never advances on rejection; a rejected Candidate
never becomes the next segment's previous-canonical source; a same-segment
reroll never triggers a fresh full LLM planning call) purely from the code
structure of advance_continuation_after_approval, without an executable
regression exercising the actual real reject-and-retry HTTP route. This
closes that gap: a real 3-segment continuation, with segment 2's first
Candidate genuinely rejected and rerolled through
/review/candidates/{id}/reject-and-retry, before the replacement Candidate
is approved and the plan is driven to completion.
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_lf2_r4t_f14d1_dialogue_continuation_live import (
    _approve,
    _no_startup_recovery,
    _seed_episode,
    _seed_segment1_candidate,
)

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    Clip,
    DialogueContinuationPlanRecord,
    DialogueContinuationSegmentRecord,
    PipelineRun,
    Reference,
    RenderJob,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus, RenderJobStatus
from h3_studio.main import create_app


def _simulate_render_completion(
    application: FastAPI, *, episode_id: uuid.UUID, candidate_id: uuid.UUID, clip_id: uuid.UUID,
) -> None:
    """Out of scope: real rendering (sec.17). No real render worker runs in
    this test, so the Candidate/Clip/PipelineRun/RenderJob state a completed
    render would normally leave behind is written directly here -- the same
    simulated-completion boundary used throughout this test, never touching
    Reference staging, Candidate persistence, or continuation wiring."""
    with application.state.session_factory() as session:
        candidate = session.get(Candidate, candidate_id)
        candidate.status = CandidateStatus.REVIEW_PENDING
        output_root = application.state.settings.resolved_comfyui_output_root
        video_relative = f"d1r/video/{candidate_id.hex[:8]}.mp4"
        latent_relative = f"d1r/latent/{candidate_id.hex[:8]}.safetensors"
        (output_root / video_relative).parent.mkdir(parents=True, exist_ok=True)
        (output_root / latent_relative).parent.mkdir(parents=True, exist_ok=True)
        (output_root / video_relative).write_bytes(f"video-bytes-{candidate_id.hex[:8]}".encode())
        (output_root / latent_relative).write_bytes(f"latent-bytes-{candidate_id.hex[:8]}".encode())
        candidate.video_path = video_relative
        candidate.latent_path = latent_relative
        candidate.output_metadata_json = {
            **(candidate.output_metadata_json or {}),
            "video_artifact": {
                "node_id": "92", "output_key": "video",
                "sha256": hashlib.sha256((output_root / video_relative).read_bytes()).hexdigest(),
            },
            "continuity_frames": {
                "last_frame_sha256": hashlib.sha256(f"last-frame-{candidate_id.hex[:8]}".encode()).hexdigest(),
            },
        }
        clip = session.get(Clip, clip_id)
        clip.status = ClipStatus.REVIEW_PENDING
        for run in session.scalars(
            select(PipelineRun).where(PipelineRun.episode_id == episode_id, PipelineRun.status == "RUNNING")
        ):
            run.status = "COMPLETE"
        for job in session.scalars(
            select(RenderJob).where(
                RenderJob.candidate_id == candidate_id,
                RenderJob.status.in_(
                    (RenderJobStatus.SUBMITTED, RenderJobStatus.RUNNING, RenderJobStatus.QUEUED, RenderJobStatus.CREATED)
                ),
            )
        ):
            job.status = RenderJobStatus.SUCCEEDED
        session.commit()


def _make_app_with_real_reference_media(tmp_path: Path) -> FastAPI:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{tmp_path / 'studio.db'}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
        comfyui_input_root=(tmp_path / "comfyui-input"),
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _install_real_reference_media(application: FastAPI, project_id: uuid.UUID) -> None:
    project_root = application.state.settings.resolved_project_root
    media_dir = project_root / "reference_media"
    media_dir.mkdir(parents=True, exist_ok=True)
    payloads = {
        "image_luca": b"\x89PNG\r\n\x1a\nfake-still-image-bytes-luca",
        "audio_luca": b"RIFFfake-audio-bytes-luca-wav-data",
        "image_alberto": b"\x89PNG\r\n\x1a\nfake-still-image-bytes-alberto",
        "audio_alberto": b"RIFFfake-audio-bytes-alberto-wav-data",
    }
    with application.state.session_factory() as session:
        for key, payload in payloads.items():
            relative = f"reference_media/{key}.bin"
            (project_root / relative).write_bytes(payload)
            checksum = hashlib.sha256(payload).hexdigest()
            reference = session.scalar(
                select(Reference).where(Reference.project_id == project_id, Reference.key == key)
            )
            assert reference is not None
            reference.source_uri = relative
            reference.checksum = checksum
        session.commit()


def _materialize_three_segment_plan(
    application: FastAPI, *, project_id: uuid.UUID, episode_id: uuid.UUID, beat_id: uuid.UUID,
    clip1_id: uuid.UUID,
) -> str:
    from h3_studio.production.dialogue_continuation import materialize_dialogue_continuation
    from h3_studio.production.speech_contract import DialogueSegment, DialogueSplitPlan

    continuation_id = f"cont-{uuid.uuid4().hex[:12]}"
    full_text = "During the storm, I thought we had lost everything, but then I remembered."
    segments = (
        DialogueSegment(
            continuation_id=continuation_id, source_turn_order=1, segment_index=1, segment_count=3,
            speaker_key="s1", text="During the storm, I thought", is_final=False, estimated_speech_sec=2.5,
        ),
        DialogueSegment(
            continuation_id=continuation_id, source_turn_order=1, segment_index=2, segment_count=3,
            speaker_key="s1", text="we had lost everything.", is_final=False, estimated_speech_sec=1.5,
        ),
        DialogueSegment(
            continuation_id=continuation_id, source_turn_order=1, segment_index=3, segment_count=3,
            speaker_key="s1", text="but then I remembered.", is_final=True, estimated_speech_sec=1.5,
        ),
    )
    split_plan = DialogueSplitPlan.from_segments(
        source_text=full_text, effective_new_footage_sec=4.25, segments=segments,
    )
    with application.state.session_factory() as session:
        materialize_dialogue_continuation(
            session,
            project_id=project_id, episode_id=episode_id, beat_id=beat_id,
            dramatic_unit_id="unit-confession",
            split_plan=split_plan,
            accepted_clip_count=0,
            beat_max_clip_budget=3,
        )
        first_segment = session.scalar(
            select(DialogueContinuationSegmentRecord).where(
                DialogueContinuationSegmentRecord.continuation_id == continuation_id,
                DialogueContinuationSegmentRecord.segment_index == 1,
            )
        )
        first_segment.clip_id = clip1_id
        session.commit()
    return continuation_id


def _no_llm_no_render(monkeypatch, call_count: dict[str, int]):
    import h3_studio.api.routes.planning as planning_module
    from h3_studio.integrations.comfyui.client import ComfyUIClient
    from h3_studio.integrations.comfyui.types import PromptSubmission

    class _CallCountingFakeProvider:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            call_count["n"] += 1
            raise AssertionError("no full LLM planning call is expected for a known continuation segment")

    monkeypatch.setattr(planning_module, "LlamaCppProvider", _CallCountingFakeProvider)

    async def _no_object_info(_request):
        return None

    monkeypatch.setattr(planning_module, "_comfyui_object_info", _no_object_info)

    async def _fake_submit(self, workflow, *, client_id=None, extra_data=None):
        return PromptSubmission(prompt_id=f"fake-{uuid.uuid4().hex[:8]}", queue_number=1)

    monkeypatch.setattr(ComfyUIClient, "submit", _fake_submit)


def test_rejected_middle_segment_reroll_and_completion(tmp_path: Path, monkeypatch) -> None:
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    _install_real_reference_media(application, project_id)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)
    _materialize_three_segment_plan(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id, clip1_id=clip1_id,
    )

    call_count = {"n": 0}
    _no_llm_no_render(monkeypatch, call_count)

    with TestClient(application) as client:
        # 1. Approve segment 1 -> segment 2's Candidate A is prepared.
        result1 = _approve(client, cand1_id)
        assert result1.get("auto_next_status") == "SUBMITTED", result1

        with application.state.session_factory() as session:
            plan = session.scalar(
                select(DialogueContinuationPlanRecord).where(
                    DialogueContinuationPlanRecord.episode_id == episode_id
                )
            )
            plan_id = plan.id
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            segment2_clip_id = segments[1].clip_id
            candidate_a = session.scalar(select(Candidate).where(Candidate.clip_id == segment2_clip_id))
            assert candidate_a is not None
            cand_a_id = candidate_a.id

        _simulate_render_completion(
            application, episode_id=episode_id, candidate_id=cand_a_id, clip_id=segment2_clip_id,
        )

        # 2. Reject Candidate A through the real supported rejection path.
        reject_response = client.post(
            f"/api/v1/review/candidates/{cand_a_id}/reject-and-retry",
            json={"reasons": ["QUALITY_ISSUE"], "review_notes": "not usable"},
        )
        assert reject_response.status_code == 200, reject_response.text
        reroll_result = reject_response.json()

        # 3. Immediately after rejection: continuation state must be
        # untouched -- still ACTIVE, still pointing at segment 2, and
        # Candidate A must never have become the approved/canonical source.
        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.status == "ACTIVE"
            assert plan.current_segment_index == 2
            segment2 = session.scalar(
                select(DialogueContinuationSegmentRecord).where(
                    DialogueContinuationSegmentRecord.plan_id == plan_id,
                    DialogueContinuationSegmentRecord.segment_index == 2,
                )
            )
            assert segment2.status != "APPROVED"
            assert segment2.approved_candidate_id != cand_a_id
            assert segment2.approved_candidate_id is None

            candidate_a = session.get(Candidate, cand_a_id)
            assert candidate_a.status == CandidateStatus.REJECTED

            segment2_clip = session.get(Clip, segment2_clip_id)
            assert segment2_clip.canonical_candidate_id != cand_a_id
            assert segment2_clip.canonical_candidate_id is None

        assert call_count["n"] == 0, "reroll must not trigger a fresh full LLM planning call"

        # 4. The reroll must produce a NEW Candidate B for the SAME segment
        # 2 Clip -- same semantic dialogue obligation, no new continuation
        # plan, LOAD source still segment 1's APPROVED Candidate.
        with application.state.session_factory() as session:
            plans = session.scalars(
                select(DialogueContinuationPlanRecord).where(
                    DialogueContinuationPlanRecord.episode_id == episode_id
                )
            ).all()
            assert len(plans) == 1, "reroll must not create a second continuation plan"

            candidates_on_clip2 = session.scalars(
                select(Candidate).where(Candidate.clip_id == segment2_clip_id)
            ).all()
            assert len(candidates_on_clip2) == 2, reroll_result
            cand_b = next(c for c in candidates_on_clip2 if c.id != cand_a_id)
            cand_b_id = cand_b.id
            assert cand_b.status != CandidateStatus.REJECTED

            spec_b = cand_b.clip_spec_json
            dialogue_texts_b = [turn.get("text") for turn in (spec_b.get("dialogue_turns") or [])]
            assert dialogue_texts_b == ["we had lost everything."]

            clip2 = session.get(Clip, segment2_clip_id)
            assert clip2.previous_canonical_clip_id == clip1_id

        _simulate_render_completion(
            application, episode_id=episode_id, candidate_id=cand_b_id, clip_id=segment2_clip_id,
        )

        # 5. Approve Candidate B -- continuation must advance exactly once,
        # to segment 3, sourced from Candidate B (not the rejected A).
        result2 = _approve(client, cand_b_id)
        assert result2.get("auto_next_status") == "SUBMITTED", result2

        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.status == "ACTIVE"
            assert plan.current_segment_index == 3
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            assert segments[1].status == "APPROVED"
            assert segments[1].approved_candidate_id == cand_b_id
            assert segments[2].status == "CURRENT"
            assert segments[2].previous_canonical_candidate_id == cand_b_id

            segment3_clip_id = segments[2].clip_id
            segment3_clip = session.get(Clip, segment3_clip_id)
            assert segment3_clip.previous_canonical_clip_id == segment2_clip_id

            candidate3 = session.scalar(select(Candidate).where(Candidate.clip_id == segment3_clip_id))
            assert candidate3 is not None
            spec3 = candidate3.clip_spec_json
            dialogue_texts_3 = [turn.get("text") for turn in (spec3.get("dialogue_turns") or [])]
            assert dialogue_texts_3 == ["but then I remembered."]
            cand3_id = candidate3.id

        _simulate_render_completion(
            application, episode_id=episode_id, candidate_id=cand3_id, clip_id=segment3_clip_id,
        )

        # 6. Final segment approval completes the plan.
        result3 = _approve(client, cand3_id)
        assert result3.get("candidate_status") == "APPROVED", result3

        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.status == "COMPLETED"

        # Segment 3 was final: the auto-next chain now legitimately moves on
        # to preparing the Beat's NEXT (normal, non-continuation) Clip,
        # which correctly DOES require a real LLM call -- D1/D1R's
        # zero-LLM-call requirement is scoped to KNOWN continuation
        # segments only, not to what comes after the plan completes. The
        # stub raises on construction, so this is exactly the one expected
        # call, surfaced as a FAILED (not blocking) auto-next status on the
        # otherwise-successful segment-3 approval.
        assert call_count["n"] == 1
        assert "FAILED" in str(result3.get("auto_next_status"))
