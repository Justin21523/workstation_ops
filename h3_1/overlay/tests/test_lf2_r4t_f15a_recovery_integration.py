"""LF2-R4T-F15-A: real-shape integration tests --

1. the /episodes/{id}/production-feasibility route against a real seeded
   episode (reusing the D1 fixture helpers -- no ComfyUI, no LLM, no H3);
2. the exact real F14-H stale-command shape (a RECOVERABLE ProductionCommand
   whose checkpoint reached TARGET_RESOLVED before this milestone existed)
   must not silently resume when canonical authority has since moved; the
   same shape, stamped and unchanged, must still resume normally.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from test_lf2_r4t_f14d1_dialogue_continuation_live import _make_app, _seed_episode

from h3_studio.db.models import Episode, ProductionCommand
from h3_studio.production.checkpoint_compatibility import build_checkpoint_compatibility_stamp
from h3_studio.production.continuous_production import resume_production_command


def test_production_feasibility_route_returns_feasible_for_generous_episode(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _beat_id, _project_id = _seed_episode(application)
    client = TestClient(application)
    response = client.get(f"/api/v1/planning/episodes/{episode_id}/production-feasibility")
    assert response.status_code == 200
    body = response.json()
    assert body["feasibility_status"] == "FEASIBLE"
    assert body["evidence_source"].startswith("story.runtime_budget.EpisodeRuntimeAllocator")


def test_production_feasibility_route_404_for_missing_episode(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    client = TestClient(application)
    response = client.get(f"/api/v1/studio/episodes/{uuid.uuid4()}/production-feasibility")
    assert response.status_code == 404


class _FakeRequest:
    def __init__(self, application) -> None:
        self.app = type("App", (), {"state": application.state})()


def _make_stale_command(
    application, episode_id: uuid.UUID, project_id: uuid.UUID, *, stamped: bool, canonical_clip_id: str | None
) -> uuid.UUID:
    with application.state.session_factory() as session:
        checkpoint = {"target": {"clip_id": "clip-13", "last_canonical_clip_id": canonical_clip_id}}
        if stamped:
            checkpoint["compatibility"] = build_checkpoint_compatibility_stamp(
                last_canonical_clip_id=canonical_clip_id,
                target_clip_id="clip-13",
                target_beat_id="beat-x",
                workflow_profile_key="h3_continue_voicelock",
            )
        command = ProductionCommand(
            episode_id=episode_id,
            project_id=project_id,
            command_type="GENERATE_NEXT",
            idempotency_key=f"stale-{uuid.uuid4()}",
            source="TEST",
            status="RECOVERABLE",
            current_stage="TARGET_RESOLVED",
            last_successful_stage="TARGET_RESOLVED",
            retryable=True,
            scope_snapshot_json={"project_id": str(project_id), "episode_id": str(episode_id)},
            target_snapshot_json={"production_target": {"clip_id": "clip-13"}},
            checkpoint_json=checkpoint,
        )
        session.add(command)
        session.commit()
        return command.id


def test_real_f14h_shaped_stale_unstamped_command_does_not_silently_resume(tmp_path: Path) -> None:
    """Reproduces the real F14-H incident shape: a RECOVERABLE command that
    reached TARGET_RESOLVED before F15-A's compatibility stamping existed.
    Must fail closed, never silently continue under
    auto_produce_next -- proving STALE_COMMAND_RESUMED_COUNT == 0 for this
    exact shape."""
    application = _make_app(tmp_path)
    episode_id, _beat_id, project_id = _seed_episode(application)
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        real_current_canonical = str(episode.last_canonical_clip_id) if episode.last_canonical_clip_id else "none"
    command_id = _make_stale_command(
        application, episode_id, project_id, stamped=False, canonical_clip_id="some-stale-clip-id"
    )

    stale_command_resumed_count = 0
    try:
        asyncio.run(resume_production_command(_FakeRequest(application), command_id))
        stale_command_resumed_count += 1
    except ValueError as exc:
        assert "CHECKPOINT_RESUME_BLOCKED: LEGACY_UNVERIFIABLE" in str(exc)
    assert stale_command_resumed_count == 0
    del real_current_canonical


def test_real_f14h_shaped_command_with_drifted_canonical_authority_does_not_resume(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _beat_id, project_id = _seed_episode(application)
    # Stamped at creation time against a canonical clip id that is NOT the
    # episode's real current one -- simulating canonical authority having
    # moved on since the checkpoint was written.
    command_id = _make_stale_command(
        application, episode_id, project_id, stamped=True, canonical_clip_id="a-since-superseded-clip-id"
    )

    stale_command_resumed_count = 0
    try:
        asyncio.run(resume_production_command(_FakeRequest(application), command_id))
        stale_command_resumed_count += 1
    except ValueError as exc:
        assert "CHECKPOINT_RESUME_BLOCKED: STALE_CANONICAL_AUTHORITY" in str(exc)
    assert stale_command_resumed_count == 0


def test_compatible_command_with_matching_canonical_authority_resumes(tmp_path: Path) -> None:
    """COMPATIBLE_COMMAND_FALSE_BLOCK_COUNT == 0: a command stamped against
    the episode's ACTUAL current canonical clip id (here: None, since this
    fresh fixture episode has no approved Clip yet) must not be blocked by
    the compatibility gate -- it should proceed into auto_produce_next and
    fail (or succeed) only for ordinary reasons unrelated to compatibility."""
    application = _make_app(tmp_path)
    episode_id, _beat_id, project_id = _seed_episode(application)
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        real_current_canonical = str(episode.last_canonical_clip_id) if episode.last_canonical_clip_id else None
    command_id = _make_stale_command(
        application,
        episode_id,
        project_id,
        stamped=True,
        canonical_clip_id=real_current_canonical,
    )

    compatibility_false_blocked = False
    try:
        asyncio.run(resume_production_command(_FakeRequest(application), command_id))
    except Exception as exc:
        # only cares whether the F15-A compatibility gate itself blocked the
        # resume. Anything downstream of that gate (no real LLM/ComfyUI
        # reachable in this unit test) is an ordinary, unrelated
        # infrastructure outcome for this minimal fixture, not a
        # compatibility-gate false block.
        if "CHECKPOINT_RESUME_BLOCKED" in str(exc):
            compatibility_false_blocked = True
    assert not compatibility_false_blocked
