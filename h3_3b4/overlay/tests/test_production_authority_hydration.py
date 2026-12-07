from __future__ import annotations

import uuid

import pytest

from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.authority_hydration import (
    HydratedProductionAuthority,
    ProductionAuthorityHydrationError,
    hydrate_post_clipspec_authority,
    hydrate_pre_plan_authority,
)
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Qualification episode",
        episode={"title": "Qualification episode", "target_runtime_sec": 600},
        current_act={"id": "act-1", "title": "Act"},
        current_scene={"id": "scene-1", "title": "Cabin", "participants": ["Zara"]},
        current_beat={"id": "beat-1", "title": "Navigation log"},
        act_title="Act",
        scene_title="Cabin",
        beat_title="Navigation log",
        goal="Complete the navigation account",
        conflict="The account must remain precise",
        entry_state={"location": "navigation table"},
        required_change="Deliver the concluding account",
        exit_state={"location": "navigation table", "account": "complete"},
        valid_speakers=("zara",),
        current_temporal_authority={"location": "cabin", "lighting": "late afternoon"},
        clip_planning_envelope={
            "act_id": "act-1", "scene_id": "scene-1", "beat_id": "beat-1",
            "current_temporal_state": {"location": "cabin", "lighting": "late afternoon"},
        },
    )


def _spec() -> ClipSpec:
    binding = SpeakerBinding(
        speaker_key="zara", subject_index=1, character_label="Zara",
        picture_slot_indexes=(1,), audio_slot_index=1,
    )
    return ClipSpec(
        purpose="Conclude the navigation account",
        story_intent="Reflective resolve",
        style="Stylized 3D animation",
        continuity="Continue in the same cabin at the navigation table",
        camera="Medium shot holding Zara at the table",
        actions="Zara traces the final mark on the chart",
        audio="Rain and quiet cabin creaks",
        ending_state="Zara closes her mouth and remains silent",
        bindings=(binding,),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="zara", text="The account is complete."),),
        first_speaker="zara", last_speaker="zara", silent_tail_seconds=0.7,
    )


def test_pre_plan_hydration_uses_existing_typed_builders(monkeypatch: pytest.MonkeyPatch) -> None:
    packet = _packet()
    class FakeSession:
        def get(self, _model: object, _episode_id: uuid.UUID) -> object:
            return object()
    monkeypatch.setattr(
        "h3_studio.production.authority_hydration.build_production_context",
        lambda *args, **kwargs: {"checks": [], "phase": "PRE_PLANNING"},
    )
    monkeypatch.setattr(
        "h3_studio.production.authority_hydration.build_story_packet_context",
        lambda *args, **kwargs: packet.model_dump(mode="json"),
    )
    result = hydrate_pre_plan_authority(FakeSession(), uuid.uuid4())  # type: ignore[arg-type]
    assert isinstance(result, HydratedProductionAuthority)
    assert result.stage == "PRE_PLAN"
    assert result.story_packet.current_scene == packet.current_scene


def test_pre_plan_hydration_fails_closed_on_authority_blocker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "h3_studio.production.authority_hydration.build_production_context",
        lambda *args, **kwargs: {"checks": [{"status": "BLOCKED", "code": "STORY_BEAT_MISSING"}]},
    )
    with pytest.raises(ProductionAuthorityHydrationError, match="STORY_BEAT_MISSING"):
        hydrate_pre_plan_authority(object(), uuid.uuid4())


def test_post_clipspec_hydration_completes_deterministic_ending() -> None:
    pre = HydratedProductionAuthority(
        stage="PRE_PLAN", story_packet=_packet(), production_context={"phase": "PRE_PLANNING"}
    )
    result = hydrate_post_clipspec_authority(pre, _spec())
    assert result.stage == "POST_CLIPSPEC"
    assert result.clip_spec is not None
    ending = result.clip_spec.planned_ending_state
    assert ending is not None
    assert ending.environment_state["location"] == "cabin"
    assert ending.camera_state
    assert ending.story_state["beat_id"] == "beat-1"
    assert ending.speaker_boundary["last_speaker"] == "zara"


def test_post_clipspec_requires_pre_plan_stage() -> None:
    post = HydratedProductionAuthority(
        stage="POST_CLIPSPEC", story_packet=_packet(), production_context={}
    )
    with pytest.raises(ProductionAuthorityHydrationError, match="PRE_PLAN"):
        hydrate_post_clipspec_authority(post, _spec())
