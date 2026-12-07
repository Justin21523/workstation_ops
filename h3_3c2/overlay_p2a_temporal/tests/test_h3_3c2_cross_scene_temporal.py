"""Unit test for cross-scene temporal transition authorization in r5-v3 (sunset -> daytime)."""

from __future__ import annotations

from h3_studio.db.models import EpisodePromptSetting, PromptScene
from h3_studio.domain.enums import SceneTransitionMode
from h3_studio.planning.h3_prompt_v3.apply import apply_v3_scene_packet_authority
from h3_studio.planning.quality_gate import validate_execution_prompt_temporal_leak
from h3_studio.planning.schemas import StoryPacket
from tests.test_h3_3b5_a1 import _seed_two_clip_episode


def test_cross_scene_transition_clears_prior_temporal_ending_and_authorizes(session, tmp_path) -> None:
    _clip1, clip2, _cand1, _ref, _ending = _seed_two_clip_episode(session, tmp_path / "ep", compiler="v3")
    proj_id = clip2.episode.project_id
    if session.get(PromptScene, (proj_id, "kitchen_day")) is None:
        session.add(
            PromptScene(
                project_id=proj_id,
                scene_id="kitchen_day",
                location="Farmhouse kitchen.",
                time_of_day="daytime",
                lighting="bright natural sunlight",
                landmarks="wooden table",
                ambience="quiet kitchen",
                people_policy="cast_only",
                default_blocking_json={"s1": "left"},
                source_note="draft: test",
            )
        )
        session.flush()

    packet = StoryPacket(
        episode_title="Ep",
        clip_index=2,
        act_title="Act 1",
        scene_title="Scene 2",
        beat_title="Beat 1",
        goal="Move indoors",
        conflict="Time shift",
        required_change="Cut to kitchen",
        scene_transition_authority=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        current_temporal_authority={"time_of_day": "sunset", "lighting_phase": "orange sunset"},
        previous_actual_ending_state={
            "environment_state": {"time_of_day": "sunset", "lighting_phase": "orange sunset", "location": "cove"}
        },
        clip_planning_envelope={"temporal_transition_authorized": False},
    )
    updated = apply_v3_scene_packet_authority(session, clip2, {"scene_id": "kitchen_day"}, packet)
    assert updated.current_temporal_authority["time_of_day"] == "daytime"
    assert updated.previous_actual_ending_state == {}
    assert updated.clip_planning_envelope["temporal_transition_authorized"] is True
    assert validate_execution_prompt_temporal_leak("Bright natural sunlight fills kitchen_day.", updated) == []

    # Same-scene continuation after cut MUST preserve previous_actual_ending_state even when changed=True
    same_scene_packet = packet.model_copy(
        update={
            "scene_transition_authority": SceneTransitionMode.SAME_SCENE_CONTINUATION,
            "previous_actual_ending_state": {
                "environment_state": {"time_of_day": "daytime", "lighting_phase": "bright natural sunlight"},
                "evidence": {"rendered_video_sha256": "abc", "final_frame_sha256": "def"},
            },
        }
    )
    same_updated = apply_v3_scene_packet_authority(session, clip2, {"scene_id": "kitchen_day"}, same_scene_packet)
    assert same_updated.current_temporal_authority["time_of_day"] == "daytime"
    assert same_updated.previous_actual_ending_state["evidence"]["rendered_video_sha256"] == "abc"

    # Cross-speaker echo ("WHAT?!") in v3 is authorized, while same-speaker exact repeat remains blocked
    echo_packet = same_scene_packet.model_copy(
        update={
            "recent_accepted_clips": (
                {"clip_spec": {"dialogue_turns": [{"speaker_key": "s1", "text": "WHAT?!"}]}},
            )
        }
    )
    diff_spk = apply_v3_scene_packet_authority(
        session, clip2, {"scene_id": "kitchen_day", "dialogue_turns": [{"speaker_key": "s2", "text": "WHAT?!"}]}, echo_packet
    )
    assert diff_spk.clip_planning_envelope.get("authored_callback_allowed") is True
    same_spk = apply_v3_scene_packet_authority(
        session, clip2, {"scene_id": "kitchen_day", "dialogue_turns": [{"speaker_key": "s1", "text": "WHAT?!"}]}, echo_packet
    )
    assert same_spk.clip_planning_envelope.get("authored_callback_allowed") is not True

    # When prompt_compiler == "off", story_packet stays untouched
    setting = session.get(EpisodePromptSetting, clip2.episode_id)
    setting.prompt_compiler = "off"
    session.flush()
    untouched = apply_v3_scene_packet_authority(session, clip2, {"scene_id": "kitchen_day"}, packet)
    assert untouched is packet
