"""LF2-R4T-F15-C: /advance's production-feasibility preflight automatically
becomes reserve-aware once an Episode's settings_json configures a reserve --
no second integration path, no separate reserve-aware route."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from test_lf2_r4t_f14d1_dialogue_continuation_live import _make_app, _seed_episode

from h3_studio.db.models import Episode, PipelineRun
from h3_studio.production.feasibility_preflight import EVIDENCE_KEY
from h3_studio.story.production_expansion_reserve import (
    RESERVE_CLIP_COUNT_SETTINGS_KEY,
    RUNTIME_POLICY_SETTINGS_KEY,
)

ADVANCE_PATH = "/api/v1/pipeline/episodes/{episode_id}/advance"


def _configure_reserve(application, episode_id: uuid.UUID, reserve_clip_count: int) -> None:
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        assert episode is not None
        settings = dict(episode.settings_json or {})
        settings[RUNTIME_POLICY_SETTINGS_KEY] = {RESERVE_CLIP_COUNT_SETTINGS_KEY: reserve_clip_count}
        episode.settings_json = settings
        session.commit()


def test_advance_preflight_automatically_reflects_configured_reserve(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _beat_id, _project_id = _seed_episode(application)
    _configure_reserve(application, episode_id, reserve_clip_count=3)
    client = TestClient(application)
    payload = {
        "seed": 1, "output_prefix": "p", "latent_prefix": "l",
        "idempotency_key": f"f15c-{uuid.uuid4()}",
    }

    client.post(ADVANCE_PATH.format(episode_id=episode_id), json=payload)

    with application.state.session_factory() as session:
        run = session.query(PipelineRun).filter(PipelineRun.idempotency_key == payload["idempotency_key"]).one()
        evidence = run.planning_evidence_json.get(EVIDENCE_KEY)
        report = evidence["report"]
        assert report["requested_reserve_clip_count"] == 3
        assert report["hard_runtime_cap_sec"] == 6000.0  # the D1 fixture's real, unchanged hard cap
        assert report["planning_runtime_target_sec"] < report["hard_runtime_cap_sec"]


def test_advance_preflight_default_zero_reserve_matches_pre_f15c_baseline(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _beat_id, _project_id = _seed_episode(application)
    client = TestClient(application)
    payload = {
        "seed": 1, "output_prefix": "p", "latent_prefix": "l",
        "idempotency_key": f"f15c-legacy-{uuid.uuid4()}",
    }

    client.post(ADVANCE_PATH.format(episode_id=episode_id), json=payload)

    with application.state.session_factory() as session:
        run = session.query(PipelineRun).filter(PipelineRun.idempotency_key == payload["idempotency_key"]).one()
        evidence = run.planning_evidence_json.get(EVIDENCE_KEY)
        report = evidence["report"]
        assert report["requested_reserve_clip_count"] == 0
        assert report["planning_runtime_target_sec"] == report["hard_runtime_cap_sec"]
        assert report["feasibility_status"] == "FEASIBLE"
