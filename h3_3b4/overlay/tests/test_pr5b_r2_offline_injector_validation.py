"""PR-5B-R2 -- Prepared Candidate Offline Injector Validation Parity.

Regression coverage for the real, reproducible defect PR-5B's rerun
acceptance found (docs/PR5B_PREFLIGHT_APP_ACCEPTANCE.md, "PR-5B Rerun
Results"): `prepare_planned_candidate` (POST /api/v1/planning/prepare-
candidate) called `prepare_candidate_generation` without `object_info`/
`input_root`, so `offline_injector_validation` was never populated. Every
Candidate prepared through this route was then permanently blocked at
`POST /planning/candidates/{id}/submit` with `409 RENDER_PREFLIGHT_BLOCKED`
/ `OFFLINE_INJECTOR_REQUIRED` -- a defect invisible to PR-5B-R1's regression
tests, none of which called `/submit`.

This file proves the fix restores parity with the already-correct live-LLM
path (`auto_plan_next_clip`, which always supplies both arguments): a
prepared Candidate now carries genuine `offline_injector_validation.valid =
true` evidence, and can cross the real render preflight gate through
`/submit` up to the mocked ComfyUI network boundary (never a real H3
render). A deliberately incomplete object_info still fails closed at
preparation time, with zero Candidates persisted.

The object_info test double (tests/fixtures_object_info_h3_start.json) is a
real, accurate snapshot -- fetched once (read-only) from this machine's own
local ComfyUI installation's `/object_info` endpoint, filtered to the exact
24 node classes a real compiled H3 START workflow uses (verified against a
real Candidate's persisted `api_prompt`). Only `LoadImage`'s dropdown
"choices" list is emptied (the same minimal technique already used by the
PR-5B acceptance harness), since that list is a snapshot of a *different*
machine's own input-directory listing and is structurally incompatible with
an isolated test workspace; every other required node/input structure is
untouched, so `validate_runtime_api_prompt` genuinely evaluates the real
compiled prompt against it -- this is not a `{"valid": true}` bypass.

Uses generic characters (Nova/Theo), reusing PR-5B-R1's fixture-building
helpers directly (test_pr5b_r1_prepare_candidate_reference_staging.py) --
no character-specific production branching is introduced by this fix.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import ClassVar

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_pr5b_r1_prepare_candidate_reference_staging import (
    _get_candidate_for_clip,
    _make_app,
    _prepare_body,
    _seed_two_speaker_preset,
)

from h3_studio.db.models import Candidate
from h3_studio.integrations.comfyui.types import JobState, PromptSubmission

OBJECT_INFO_FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures_object_info_h3_start.json").read_text()
)


class _FakeComfyUIClient:
    """Network-boundary double, same pattern as the PR-5B acceptance
    harness: object_info_all() returns the real, accurate offline fixture
    (never a fabricated {"valid": true}); submit()/get_job() never contact
    real ComfyUI (no H3 render). A shared `calls` dict lets tests assert
    exact submission counts."""

    calls: ClassVar[dict[str, int]] = {"submit": 0}

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    async def __aenter__(self) -> _FakeComfyUIClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def object_info_all(self) -> dict:
        return OBJECT_INFO_FIXTURE

    async def submit(self, workflow, *, client_id=None, extra_data=None) -> PromptSubmission:
        _FakeComfyUIClient.calls["submit"] += 1
        return PromptSubmission(prompt_id=f"fake-{uuid.uuid4().hex[:12]}", queue_number=1)

    async def get_job(self, prompt_id: str):
        from h3_studio.integrations.comfyui.types import JobResult
        return JobResult(prompt_id=prompt_id, state=JobState.RUNNING)


def _install_fake_comfyui(monkeypatch) -> None:
    import h3_studio.api.routes.planning as planning_module
    import h3_studio.api.routes.review_render as review_render_module
    import h3_studio.production.render_worker as render_worker_module

    _FakeComfyUIClient.calls = {"submit": 0}
    monkeypatch.setattr(planning_module, "ComfyUIClient", _FakeComfyUIClient)
    monkeypatch.setattr(review_render_module, "ComfyUIClient", _FakeComfyUIClient)
    monkeypatch.setattr(render_worker_module, "ComfyUIClient", _FakeComfyUIClient)


# ---------------------------------------------------------------------------
# Valid case: prepare -> submit -> mocked ComfyUI submit, full chain
# ---------------------------------------------------------------------------


def test_prepare_then_submit_with_valid_offline_injection_succeeds(tmp_path: Path, monkeypatch) -> None:
    app = _make_app(tmp_path)
    seed_data = _seed_two_speaker_preset(app)
    _install_fake_comfyui(monkeypatch)

    with TestClient(app) as client:
        prep = client.post(
            "/api/v1/planning/prepare-candidate",
            json=_prepare_body(
                seed_data["clip_id"], seed=201, reference_preset_id=str(seed_data["preset_id"]),
            ),
        )
        assert prep.status_code == 202, prep.text
        candidate_id = prep.json()["candidate_id"]

        candidate = _get_candidate_for_clip(app, seed_data["clip_id"])
        meta = (candidate.workflow_snapshot_json or {}).get("metadata", {})
        offline = meta.get("offline_injector_validation")
        assert offline is not None, "offline_injector_validation must be populated after the fix"
        assert offline.get("valid") is True, offline
        # PR-5B-R1 evidence must remain intact -- this fix must not regress it.
        assert all(item.get("staging") is not None for item in meta.get("reference_snapshot", []))
        voice = meta.get("voice_authority") or {}
        assert voice.get("valid") is True
        assert voice.get("required_primary_voice_references") == 2

        submit = client.post(f"/api/v1/planning/candidates/{candidate_id}/submit")
        assert submit.status_code == 202, submit.text
        assert submit.json()["candidate_status"] == "QUEUED"

        process = client.post("/api/v1/review/render-jobs/process-queued")
        assert process.status_code == 200, process.text
        process_body = process.json()
        assert candidate_id in [str(c) for c in process_body["candidate_ids"]], process_body

    assert _FakeComfyUIClient.calls["submit"] == 1


# ---------------------------------------------------------------------------
# Fail-closed: an incomplete object_info still blocks preparation
# ---------------------------------------------------------------------------


def test_prepare_candidate_fails_closed_with_incomplete_object_info(tmp_path: Path, monkeypatch) -> None:
    app = _make_app(tmp_path)
    seed_data = _seed_two_speaker_preset(app)

    class _IncompleteComfyUIClient(_FakeComfyUIClient):
        async def object_info_all(self) -> dict:
            # Missing every node class the real H3 workflow needs --
            # validate_runtime_api_prompt must reject every node as using an
            # "unavailable class", never silently pass.
            return {}

    import h3_studio.api.routes.planning as planning_module
    import h3_studio.api.routes.review_render as review_render_module

    _IncompleteComfyUIClient.calls = {"submit": 0}
    monkeypatch.setattr(planning_module, "ComfyUIClient", _IncompleteComfyUIClient)
    monkeypatch.setattr(review_render_module, "ComfyUIClient", _IncompleteComfyUIClient)

    with TestClient(app) as client:
        prep = client.post(
            "/api/v1/planning/prepare-candidate",
            json=_prepare_body(
                seed_data["clip_id"], seed=202, reference_preset_id=str(seed_data["preset_id"]),
            ),
        )
        assert prep.status_code == 409, prep.text
        assert "offline" in prep.text.lower() or "validation" in prep.text.lower()

    with app.state.session_factory() as session:
        count = session.scalar(
            select(Candidate).where(Candidate.clip_id == seed_data["clip_id"])
        )
        assert count is None, "no Candidate may be persisted when offline validation fails"

    assert _IncompleteComfyUIClient.calls["submit"] == 0
