"""LF2-R4T-F15-B: production-feasibility preflight wired into the real
POST /pipeline/episodes/{id}/advance path (PipelineRun-based -- the actual
route the real F14-H incident and the H harness both use, distinct from
ProductionCommand/continuous_production.py's AUTO loop).

No real LLM/ComfyUI is reachable in this suite -- FEASIBLE/FEASIBLE_TIGHT
cases intentionally proceed into an ordinary, unrelated downstream
infrastructure failure (no llama-server), which is the correct way to prove
the preflight itself neither blocks nor gets silently lost.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from test_lf2_r4t_f14d1_dialogue_continuation_live import _make_app, _seed_episode

from h3_studio.db.models import Episode, PipelineRun, PipelineRunEvent
from h3_studio.domain.enums import ProductionStatus
from h3_studio.production.feasibility_preflight import EVIDENCE_KEY

ADVANCE_PATH = "/api/v1/pipeline/episodes/{episode_id}/advance"


def _advance_payload(**overrides) -> dict:
    payload = {
        "seed": 1,
        "output_prefix": "backend-owned",
        "latent_prefix": "backend-owned",
        "idempotency_key": f"f15b-{uuid.uuid4()}",
    }
    payload.update(overrides)
    return payload


def test_feasible_episode_preflight_recorded_and_advance_proceeds(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _beat_id, _project_id = _seed_episode(application)  # target_runtime_sec=6000, generous
    client = TestClient(application)
    payload = _advance_payload()

    response = client.post(ADVANCE_PATH.format(episode_id=episode_id), json=payload)
    # No real LLM reachable -- an ordinary, unrelated downstream failure is
    # expected and fine; what matters is it is NOT the preflight blocking it.
    assert response.status_code != 409 or "PRODUCTION_FEASIBILITY_DETERMINISTICALLY_INFEASIBLE" not in str(
        response.json()
    )

    with application.state.session_factory() as session:
        # advance_pipeline's OWN outer PipelineRun row (matched by the
        # caller's idempotency_key) is distinct from
        # auto_prepare_next_candidate's separate internal preparation_run
        # row (a real, pre-existing architectural fact, confirmed by
        # grounding research -- AutoPrepareNextRequest.idempotency_key
        # defaults to a fresh random UUID when not explicitly forwarded).
        run = (
            session.query(PipelineRun)
            .filter(PipelineRun.idempotency_key == payload["idempotency_key"])
            .one()
        )
        evidence = run.planning_evidence_json.get(EVIDENCE_KEY)
        assert evidence is not None
        assert evidence["operator_status"] == "SAFE_TO_PLAN"
        assert evidence["feasibility_status"] == "FEASIBLE"


def test_feasible_preflight_evidence_survives_downstream_planner_failure(tmp_path: Path) -> None:
    """Binding correction: preflight evidence written before the LLM switch
    must still be present after auto_prepare_next_candidate's own failure
    handler runs (which used to wholesale-replace planning_evidence_json)."""
    application = _make_app(tmp_path)
    episode_id, _beat_id, _project_id = _seed_episode(application)
    client = TestClient(application)
    payload = _advance_payload()

    client.post(ADVANCE_PATH.format(episode_id=episode_id), json=payload)

    with application.state.session_factory() as session:
        run = (
            session.query(PipelineRun)
            .filter(PipelineRun.idempotency_key == payload["idempotency_key"])
            .one()
        )
        # Whatever downstream failure occurred (no real LLM), the run must
        # still carry the preflight evidence recorded before it, byte/
        # semantic-hash identical to what was written pre-LLM-switch.
        evidence = run.planning_evidence_json.get(EVIDENCE_KEY)
        assert evidence is not None
        assert evidence["feasibility_status"] == "FEASIBLE"
        events = (
            session.query(PipelineRunEvent)
            .filter(PipelineRunEvent.run_id == run.id, PipelineRunEvent.event_type == "PRODUCTION_FEASIBILITY_PREFLIGHT_RECORDED")
            .all()
        )
        assert len(events) == 1
        assert events[0].payload_json["feasibility_semantic_sha256"] == evidence["feasibility_semantic_sha256"]


def _force_hard_infeasible(application, episode_id: uuid.UUID) -> None:
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        assert episode is not None
        # Beat min_clip_budget=1 costs at least start_effective_duration_sec
        # alone; an absurdly small target makes the allocator's own baseline
        # (zero pending expansion) already exceed target -- a real,
        # authoritative HARD_INFEASIBLE, not a fabricated one.
        episode.target_runtime_sec = 0.5
        session.commit()


def test_hard_infeasible_fails_fast_before_llm_switch_and_creates_no_candidate(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _beat_id, _project_id = _seed_episode(application)
    _force_hard_infeasible(application, episode_id)
    client = TestClient(application)

    response = client.post(
        ADVANCE_PATH.format(episode_id=episode_id), json=_advance_payload()
    )
    assert response.status_code == 409
    body = response.json()["detail"]
    assert body["error_code"] == "PRODUCTION_FEASIBILITY_DETERMINISTICALLY_INFEASIBLE"
    assert body["operator_status"] == "DETERMINISTICALLY_INFEASIBLE"
    assert body["human_action_required"] is True
    # Machine-readable, not a string to substring-parse.
    assert isinstance(body["feasibility_semantic_sha256"], str) and body["feasibility_semantic_sha256"]

    with application.state.session_factory() as session:
        run = session.query(PipelineRun).filter(PipelineRun.episode_id == episode_id).one()
        # Coherent terminal state -- never left RUNNING/PLANNING.
        assert run.status == "BLOCKED"
        assert run.stage == "PRODUCTION_FEASIBILITY_PREFLIGHT_BLOCKED"
        assert run.completed_at is not None
        assert run.candidate_id is None
        evidence = run.planning_evidence_json.get(EVIDENCE_KEY)
        assert evidence["operator_status"] == "DETERMINISTICALLY_INFEASIBLE"

        episode = session.get(Episode, episode_id)
        assert episode.production_status == ProductionStatus.PAUSED


def test_hard_infeasible_leaves_episode_paused_and_future_advance_rejected(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _beat_id, _project_id = _seed_episode(application)
    _force_hard_infeasible(application, episode_id)
    client = TestClient(application)

    client.post(ADVANCE_PATH.format(episode_id=episode_id), json=_advance_payload())
    # A second, distinct attempt hits the existing PAUSED guard immediately
    # -- proving no dangling/ambiguous run/episode state was left behind.
    second = client.post(ADVANCE_PATH.format(episode_id=episode_id), json=_advance_payload())
    assert second.status_code == 409
    assert second.json()["detail"] == "episode is paused"


def test_hard_infeasible_does_not_use_planning_failure_taxonomy_codes(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _beat_id, _project_id = _seed_episode(application)
    _force_hard_infeasible(application, episode_id)
    client = TestClient(application)

    response = client.post(ADVANCE_PATH.format(episode_id=episode_id), json=_advance_payload())
    body = response.json()["detail"]
    assert body["error_code"] not in {
        "PLANNING_SOFTWARE",
        "PLANNING_MODEL_OUTPUT",
        "EXECUTION_INFRASTRUCTURE",
        "H3_MODEL_ADHERENCE",
    }
