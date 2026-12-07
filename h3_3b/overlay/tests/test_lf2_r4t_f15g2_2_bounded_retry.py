"""LF2-R4T-F15-G-P2.2 Part B -- bounded IMMEDIATE_TRANSIENT_RETRY invocation.

Real HTTP approve-and-continue flow (same fixture infra as
test_lf2_r4t_f14d1r_rejected_middle_segment.py), with ComfyUIClient.submit
faked to raise a transient-classified exception on its first call and
succeed thereafter. Proves review_command_service.py's bounded retry loop
retries ONLY the narrow Phase-B auto_produce_next call (never
re-approving/re-promoting), reusing the same idempotency key, and produces
no duplicate Clip/Candidate. A second test proves a deterministic failure
(never eligible for immediate retry) still lands exactly where the
existing FAILED_RETRYABLE path expects it.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_lf2_r4t_f14d1_dialogue_continuation_live import (
    _approve,
    _seed_episode,
    _seed_segment1_candidate,
)
from test_lf2_r4t_f14d1r_rejected_middle_segment import (
    _install_real_reference_media,
    _make_app_with_real_reference_media,
    _materialize_three_segment_plan,
    _no_llm_no_render,
)

from h3_studio.db.models import Candidate, ProductionCommand
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.production.retry_disposition import RetryDisposition, classify_retry_disposition


class _CodedError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def test_transient_phase_b_failure_retries_once_with_no_duplicate(
    tmp_path: Path, monkeypatch
) -> None:
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    _install_real_reference_media(application, project_id)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)
    # A pre-materialized continuation plan means Phase B resolves a KNOWN
    # next segment -- no real LLM planning call needed, matching
    # _no_llm_no_render's own precondition (its LlamaCppProvider fake
    # raises if a full planning call is ever attempted).
    _materialize_three_segment_plan(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id, clip1_id=clip1_id,
    )

    call_count = {"n": 0}
    _no_llm_no_render(monkeypatch, call_count)

    submit_calls = {"n": 0}

    async def _flaky_submit(self, workflow, *, client_id=None, extra_data=None):
        submit_calls["n"] += 1
        if submit_calls["n"] == 1:
            raise _CodedError("COMFYUI_CONNECTION_REFUSED")
        from h3_studio.integrations.comfyui.types import PromptSubmission

        return PromptSubmission(prompt_id=f"fake-{uuid.uuid4().hex[:8]}", queue_number=1)

    # Sanity: the fake error code really does classify as transient --
    # otherwise this test would silently prove nothing.
    assert classify_retry_disposition("COMFYUI_CONNECTION_REFUSED") == (
        RetryDisposition.IMMEDIATE_TRANSIENT_RETRY
    )

    # Override _no_llm_no_render's own (always-succeeding) submit fake with
    # the flaky one for this test.
    monkeypatch.setattr(ComfyUIClient, "submit", _flaky_submit)

    with TestClient(application) as client:
        result = _approve(client, cand1_id)

    assert submit_calls["n"] == 2, "exactly one immediate retry of the narrow submit path"
    assert result.get("auto_next_status") == "SUBMITTED", result

    with application.state.session_factory() as session:
        # No duplicate Candidate/ProductionCommand was created by the retry
        # -- the SAME idempotency key resumed the same durable work.
        candidates = session.scalars(
            select(Candidate).where(Candidate.id != cand1_id)
        ).all()
        assert len(candidates) == 1, "retry must not create a duplicate next Candidate"
        commands = session.scalars(select(ProductionCommand)).all()
        idempotency_keys = [c.idempotency_key for c in commands]
        assert len(idempotency_keys) == len(set(idempotency_keys)), (
            "no duplicate ProductionCommand idempotency key from the retry"
        )


def test_deterministic_phase_b_failure_is_never_immediately_retried(
    tmp_path: Path, monkeypatch
) -> None:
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

    submit_calls = {"n": 0}

    async def _always_fails(self, workflow, *, client_id=None, extra_data=None):
        submit_calls["n"] += 1
        raise _CodedError("DIALOGUE_DURATION_OVER_BUDGET")

    assert classify_retry_disposition("DIALOGUE_DURATION_OVER_BUDGET") == (
        RetryDisposition.NON_RETRYABLE_SOFTWARE_OR_CONTRACT_FAILURE
    )

    monkeypatch.setattr(ComfyUIClient, "submit", _always_fails)

    with TestClient(application) as client:
        result = _approve(client, cand1_id)

    assert submit_calls["n"] == 1, "a deterministic failure must never be immediately retried"
    assert "FAILED" in str(result.get("auto_next_status", "")), result

    with application.state.session_factory() as session:
        phase_b = session.scalars(
            select(ProductionCommand).where(ProductionCommand.status == "FAILED_RETRYABLE")
        ).all()
        assert len(phase_b) == 1
        assert phase_b[0].error_code == "DIALOGUE_DURATION_OVER_BUDGET"
        assert phase_b[0].failure_evidence_json.get("retry_disposition") == (
            RetryDisposition.NON_RETRYABLE_SOFTWARE_OR_CONTRACT_FAILURE.value
        )
