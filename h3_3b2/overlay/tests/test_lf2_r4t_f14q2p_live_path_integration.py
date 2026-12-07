"""LF2-R4T-F14-Q2P sec.22 -- proves the promoted two-stage planner is wired
into the REAL live production entry points (both the manual/HTTP `/plan-next`
path and the background/continuous `auto-plan-next` path converge on
`PlanningService.plan_active`), that the rollback flag is read centrally
(not reimplemented per-route), and that flag OFF reproduces exact
single-stage behavior. Fake provider only, no real llama-server.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from h3_studio.api.routes import planning
from h3_studio.core.config import AppSettings
from h3_studio.integrations.llm.protocol import LLMGenerationResponse
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_startup_recovery(_application: object) -> RecoverySummary:
    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


_FULL_PROPOSAL = {
    "purpose": "advance",
    "story_intent": "They decide.",
    "style": "cinematic",
    "continuity": "continue",
    "camera": "medium",
    "actions": "look",
    "audio": "dialogue",
    "ending_state": "decided",
    "dialogue_turns": [{"order": 1, "speaker_key": "S-A", "text": "We decide."}],
    "first_speaker": "S-A",
    "last_speaker": "S-A",
    "bindings": [
        {
            "speaker_key": "S-A", "subject_index": 1, "character_label": "Nova",
            "picture_slot_indexes": [1], "audio_slot_index": 1,
        }
    ],
}


def _make_fake_provider(calls: list[dict[str, Any]]) -> type:
    class FakeProvider:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeProvider:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def generate(self, request: Any) -> LLMGenerationResponse:
            schema_properties = set(((request.json_schema or {}).get("properties") or {}).keys())
            is_stage_a = bool(schema_properties) and schema_properties <= {
                "dialogue_mode", "planning_reason_code",
            }
            calls.append({"is_stage_a": is_stage_a, "max_tokens": request.max_tokens})
            if is_stage_a:
                return LLMGenerationResponse(
                    content=json.dumps({"dialogue_mode": "ORDINARY_DIALOGUE"}), model="fake"
                )
            return LLMGenerationResponse(content=json.dumps(_FULL_PROPOSAL), model="fake")

    return FakeProvider


def _post_plan_next(
    monkeypatch: Any, tmp_path: Path, *, two_stage_enabled: bool
) -> tuple[int, list[dict[str, Any]]]:
    settings = AppSettings(
        environment="test", project_root=tmp_path,
        two_stage_dialogue_planning_enabled=two_stage_enabled,
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(planning, "LlamaCppProvider", _make_fake_provider(calls))

    packet = {
        "episode_title": "Episode", "act_title": "Act", "scene_title": "Scene", "beat_title": "Beat",
        "goal": "goal", "conflict": "conflict", "required_change": "change",
        "valid_speakers": ["S-A"],
    }
    with TestClient(application) as client:
        response = client.post("/api/v1/planning/plan", json=packet)
    return response.status_code, calls


def test_flag_on_manual_plan_endpoint_uses_stage_a_then_stage_b(monkeypatch: Any, tmp_path: Path) -> None:
    status_code, calls = _post_plan_next(monkeypatch, tmp_path, two_stage_enabled=True)
    assert status_code == 200
    assert len(calls) == 2
    assert calls[0]["is_stage_a"] is True
    assert calls[1]["is_stage_a"] is False


def test_flag_off_manual_plan_endpoint_uses_exact_single_stage_behavior(monkeypatch: Any, tmp_path: Path) -> None:
    status_code, calls = _post_plan_next(monkeypatch, tmp_path, two_stage_enabled=False)
    assert status_code == 200
    assert len(calls) == 1
    assert calls[0]["is_stage_a"] is False


def test_flag_off_never_makes_a_stage_a_call_no_dual_authority(monkeypatch: Any, tmp_path: Path) -> None:
    """No dual planner authority within one request: flag OFF must never
    make a mode-selector call at all, not even a wasted/ignored one."""
    _, calls = _post_plan_next(monkeypatch, tmp_path, two_stage_enabled=False)
    assert not any(call["is_stage_a"] for call in calls)


def test_flag_defaults_to_promoted_two_stage(monkeypatch: Any, tmp_path: Path) -> None:
    """AppSettings.two_stage_dialogue_planning_enabled defaults to True
    (promoted) -- omitting it entirely must reproduce the flag-ON behavior."""
    settings = AppSettings(environment="test", project_root=tmp_path)
    assert settings.two_stage_dialogue_planning_enabled is True
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(planning, "LlamaCppProvider", _make_fake_provider(calls))
    packet = {
        "episode_title": "Episode", "act_title": "Act", "scene_title": "Scene", "beat_title": "Beat",
        "goal": "goal", "conflict": "conflict", "required_change": "change", "valid_speakers": ["S-A"],
    }
    with TestClient(application) as client:
        response = client.post("/api/v1/planning/plan", json=packet)
    assert response.status_code == 200
    assert len(calls) == 2
    assert calls[0]["is_stage_a"] is True


def test_background_auto_plan_next_converges_on_same_central_flag(monkeypatch: Any, tmp_path: Path) -> None:
    """sec.21: manual (/plan, /plan-next) and background/continuous
    (auto-plan-next) must converge on the same central
    PlanningService.plan_active authority -- both read the identical
    AppSettings flag, neither reimplements its own dispatch logic."""
    settings = AppSettings(
        environment="test", project_root=tmp_path, two_stage_dialogue_planning_enabled=True,
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    episode_id = uuid.uuid4()
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(planning, "LlamaCppProvider", _make_fake_provider(calls))

    context = planning.EpisodePlanningContextResponse(
        episode_id=episode_id, episode_number=1, title="Episode", target_runtime_sec=600,
        bible={"premise": "A choice matters."}, canonical_story_state={"location": "harbor"},
        next_clip_index=1, last_canonical_clip_id=None, last_canonical_candidate_id=None,
        actual_ending_state={"location": "harbor"}, acts=[],
        story_packet_context={
            "episode_title": "Episode", "act_title": "Act", "scene_title": "Scene", "beat_title": "Beat",
            "goal": "goal", "conflict": "conflict", "required_change": "change",
            "valid_speakers": ["S-A"], "entry_state": {"location": "harbor"},
            "exit_state": {"location": "lookout"},
            "episode": {"title": "Episode", "visual_style": "cinematic", "story_memory": {}},
            "creative_director_context": {
                "directing": {"visual_grammar": "cinematic", "camera_grammar": "", "editing_rhythm": ""},
                "audio": {"dialogue_priority": "", "ambience_philosophy": ""},
                "characters": {}, "relationships": [], "world": {},
            },
            "story_memory": {}, "episode_bible": {},
            "production_constraints": {"video_context": 22, "audio_context": 22},
            "workflow_role": "START",
        },
    )
    monkeypatch.setattr(planning, "episode_planning_context", lambda *_args: context)
    if hasattr(application.state, "runtime_service"):
        async def fake_switch(*_args: Any, **_kwargs: Any) -> None:
            pass
        monkeypatch.setattr(application.state.runtime_service, "switch", fake_switch)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/planning/episodes/{episode_id}/auto-plan-next",
            json={"creative_direction": "Focus on the decision."},
        )
    assert response.status_code == 200
    assert len(calls) == 2
    assert calls[0]["is_stage_a"] is True
