"""LF2-R4T-F14-D1R -- true HTTP-level continuation Candidate persistence.

The D1 acceptance report documented that segment 2's Candidate could not be
persisted through the full HTTP approve-and-continue -> auto-prepare chain
in the disposable test environment, because the D1 fixture's Reference rows
used synthetic `managed:...` source URIs with no real backing media file, so
the real (unmodified, unweakened) Reference-staging step legitimately failed
with REFERENCE_STAGING_FAILED.

This closes that gap on the TEST side only: real temporary backing media
files are written under the disposable project root, with real sha256
checksums recorded on the Reference rows, so the real
production.reference_staging.stage_reference_injections code path succeeds
exactly as it would in production. No production code is modified or
bypassed for this. The one HTTP-path helper this test does bypass is the
real network call to a live ComfyUI server for object_info (an offline
node-graph validation convenience, not itself part of D1's continuation
wiring or of Reference staging) -- monkeypatched the same way the existing
D1 tests monkeypatch LlamaCppProvider, since standing up a real ComfyUI
server is out of scope (no H3/ComfyUI/workflow changes, no real rendering).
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
    _materialize_two_segment_plan,
    _no_startup_recovery,
    _seed_episode,
    _seed_segment1_candidate,
)

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    DialogueContinuationPlanRecord,
    DialogueContinuationSegmentRecord,
    Reference,
)
from h3_studio.main import create_app


def _make_app_with_real_reference_media(tmp_path: Path) -> FastAPI:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{tmp_path / 'studio.db'}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
        # The AppSettings default is a real absolute host path
        # (/mnt/c/ai_tools/comfyui/input) -- staged references must land in a
        # disposable, test-owned directory instead.
        comfyui_input_root=(tmp_path / "comfyui-input"),
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _install_real_reference_media(application: FastAPI, project_id: uuid.UUID) -> None:
    """Replace the fixture's synthetic managed: URIs with real files under
    the disposable project root, exercising the same checksum-verifying
    staging code production uses."""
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


def test_segment2_candidate_persists_via_real_http_with_real_reference_media(
    tmp_path: Path, monkeypatch,
) -> None:
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    _install_real_reference_media(application, project_id)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)
    _materialize_two_segment_plan(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id, clip1_id=clip1_id,
    )

    import h3_studio.api.routes.planning as planning_module

    call_count = {"n": 0}

    class _CallCountingFakeProvider:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            call_count["n"] += 1
            raise AssertionError("no full LLM planning call is expected for a known continuation segment")

    monkeypatch.setattr(planning_module, "LlamaCppProvider", _CallCountingFakeProvider)

    # Out of scope: standing up a real ComfyUI server. This bypasses only
    # the offline node-graph validation convenience call, never Reference
    # staging or any continuation-wiring logic.
    async def _no_object_info(_request):
        return None

    monkeypatch.setattr(planning_module, "_comfyui_object_info", _no_object_info)

    # Out of scope: real rendering (sec.17 -- no ComfyUI, no video
    # generation). approve-and-continue's auto-next chain persists segment
    # 2's Candidate FIRST (prepare_candidate_generation, the actual thing
    # this test proves) and only submits to ComfyUI afterward -- stub the
    # submission network call so this test never depends on (or attempts)
    # a real render, without touching any part of Candidate persistence,
    # Reference staging, or continuation wiring.
    from h3_studio.integrations.comfyui.client import ComfyUIClient
    from h3_studio.integrations.comfyui.types import PromptSubmission

    async def _fake_submit(self, workflow, *, client_id=None, extra_data=None):
        return PromptSubmission(prompt_id=f"fake-{uuid.uuid4().hex[:8]}", queue_number=1)

    monkeypatch.setattr(ComfyUIClient, "submit", _fake_submit)

    with TestClient(application) as client:
        result = _approve(client, cand1_id)

    assert call_count["n"] == 0
    # "SUBMITTED" -- segment 2's Candidate was persisted and the (stubbed,
    # sec.17) submission step ran; no real render was attempted.
    assert result.get("auto_next_status") == "SUBMITTED", result

    with application.state.session_factory() as session:
        plan = session.scalar(
            select(DialogueContinuationPlanRecord).where(DialogueContinuationPlanRecord.episode_id == episode_id)
        )
        segments = session.scalars(
            select(DialogueContinuationSegmentRecord)
            .where(DialogueContinuationSegmentRecord.plan_id == plan.id)
            .order_by(DialogueContinuationSegmentRecord.segment_index)
        ).all()
        segment2_clip_id = segments[1].clip_id
        assert segment2_clip_id is not None

        # Submission (stubbed above) advances status past REVIEW_PENDING --
        # persistence itself is what this test proves, so match on clip_id
        # only.
        candidate2 = session.scalar(select(Candidate).where(Candidate.clip_id == segment2_clip_id))
        assert candidate2 is not None, "segment 2 Candidate must be persisted, not merely proved until staging failed"

        spec = candidate2.clip_spec_json
        dialogue_texts = [turn.get("text") for turn in (spec.get("dialogue_turns") or [])]
        assert dialogue_texts == ["we had lost everything."]
        assert "During the storm, I thought" not in dialogue_texts
        assert "During the storm, I thought" not in str(spec)

        reference_snapshot = (
            (candidate2.workflow_snapshot_json or {}).get("metadata", {}).get("reference_snapshot", [])
        )
        assert reference_snapshot, "candidate must carry a staged reference snapshot"
        for item in reference_snapshot:
            # A non-empty staged input_path is only reachable once
            # stage_reference_injections has verified the source file exists
            # under project_root and its sha256 matches the Reference's
            # recorded checksum -- proof the real (unweakened) staging
            # code path ran successfully against the real temp media.
            assert item.get("input_path")
            assert item.get("reference_id")

        # sec.15: previous canonical Candidate is segment 1's APPROVED one.
        assert segments[1].previous_canonical_candidate_id == cand1_id
