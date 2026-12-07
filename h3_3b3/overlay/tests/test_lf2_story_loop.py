from __future__ import annotations

from h3_studio.db.models import Act, Beat, Clip, Episode, Project, Scene
from h3_studio.domain.enums import ClipStatus
from h3_studio.story.packet import build_story_packet_context
from h3_studio.story.progress import resolve_story_position_for_next_clip, resolve_story_progress


def test_story_packet_is_bounded_and_contains_hierarchy_and_actual_ending(session) -> None:
    project = Project(name="Packet", slug="packet", settings_json={"visual_style": "stylized"})
    episode = Episode(project=project, episode_number=1, title="Episode", target_runtime_sec=660)
    act = Act(episode=episode, sequence_number=1, title="Act One", purpose="Test")
    scene = Scene(act=act, sequence_number=1, title="Harbor", location="Harbor")
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="Decision",
        trigger="A choice arrives",
        required_events_json=["choice"],
        min_clip_budget=1,
        target_clip_budget=2,
        max_clip_budget=3,
        exit_condition="The choice is made",
    )
    clip = Clip(
        episode=episode,
        act=act,
        scene=scene,
        beat=beat,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        purpose="Make the choice",
        actual_ending_state_json={"completed_events": [], "exit_condition_met": False},
    )
    episode.last_canonical_clip = clip
    session.add(project)
    session.commit()

    packet = build_story_packet_context(episode, runtime_first_enabled=True)

    assert packet["current_act"]["title"] == "Act One"
    assert packet["current_scene"]["title"] == "Harbor"
    assert packet["current_beat"]["title"] == "Decision"
    assert packet["previous_actual_ending_state"]["exit_condition_met"] is False
    assert packet["episode"]["visual_style"] == "stylized"
    assert len(packet["recent_accepted_clips"]) <= 5
    assert "workflow_profile_id" not in packet
    assert "reference_ids" not in packet


def test_story_progress_requires_explicit_actual_exit_evidence(session) -> None:
    project = Project(name="Progress", slug="progress", settings_json={})
    episode = Episode(project=project, episode_number=1, title="Episode", target_runtime_sec=60)
    act = Act(episode=episode, sequence_number=1, title="Act")
    scene = Scene(act=act, sequence_number=1, title="Scene")
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="Beat",
        required_events_json=["done"],
        min_clip_budget=1,
        target_clip_budget=1,
        max_clip_budget=2,
    )
    clip = Clip(
        episode=episode,
        act=act,
        scene=scene,
        beat=beat,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        actual_ending_state_json={"completed_events": [], "exit_condition_met": False},
    )
    episode.last_canonical_clip = clip
    session.add(project)
    session.commit()

    progress = resolve_story_progress(episode, runtime_first_enabled=True)
    assert progress.status == "STAY_ON_CURRENT_BEAT"
    assert progress.beat_id == str(beat.id)

    clip.actual_ending_state_json = {"completed_events": ["done"], "exit_condition_met": True}
    session.commit()
    assert resolve_story_progress(episode, runtime_first_enabled=True).status == "EPISODE_COMPLETE"


def test_confirmed_story_tree_with_no_accepted_clips_starts_at_first_beat(session) -> None:
    project = Project(name="Empty Progress", slug="empty-progress")
    episode = Episode(project=project, episode_number=1, title="Pilot", target_runtime_sec=60)
    act = Act(episode=episode, sequence_number=1, title="Act One")
    scene = Scene(act=act, sequence_number=1, title="Opening")
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="First turn",
        min_clip_budget=1,
        target_clip_budget=2,
        max_clip_budget=3,
    )
    session.add(project)
    session.commit()

    progress = resolve_story_progress(episode, runtime_first_enabled=True)

    assert progress.status != "EPISODE_COMPLETE"
    assert progress.act_id == str(act.id)
    assert progress.scene_id == str(scene.id)
    assert progress.beat_id == str(beat.id)


def test_next_story_position_counts_accepted_clips_within_the_current_beat(session) -> None:
    project = Project(name="Position", slug="position")
    episode = Episode(project=project, episode_number=1, title="Pilot", target_runtime_sec=60)
    act = Act(episode=episode, sequence_number=1, title="Act")
    scene = Scene(act=act, sequence_number=1, title="Scene")
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="Beat",
        required_events_json=["first", "second"],
        min_clip_budget=3,
        target_clip_budget=4,
        max_clip_budget=5,
    )
    clip = Clip(
        episode=episode,
        act=act,
        scene=scene,
        beat=beat,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        actual_ending_state_json={"completed_events": ["first"], "exit_condition_met": False},
    )
    session.add_all([project, act, scene, beat, clip])
    session.commit()

    position = resolve_story_position_for_next_clip(episode, runtime_first_enabled=True)
    assert position.clip_index == 2
    assert position.beat_clip_number == 2
    assert position.beat_id == str(beat.id)
    assert position.required_events_remaining == ("second",)


def test_approved_progress_unions_events_from_all_approved_clips(session) -> None:
    project = Project(name="Events", slug="events")
    episode = Episode(project=project, episode_number=1, title="Pilot", target_runtime_sec=60)
    act = Act(episode=episode, sequence_number=1, title="Act")
    scene = Scene(act=act, sequence_number=1, title="Scene")
    beat = Beat(scene=scene, sequence_number=1, title="Beat", required_events_json=["a", "b"])
    clip1 = Clip(
        episode=episode, act=act, scene=scene, beat=beat, clip_index=1,
        status=ClipStatus.ACCEPTED,
        actual_ending_state_json={"completed_events": ["a"], "exit_condition_met": False},
    )
    clip2 = Clip(
        episode=episode, act=act, scene=scene, beat=beat, clip_index=2,
        status=ClipStatus.ACCEPTED,
        actual_ending_state_json={"completed_events": ["b"], "exit_condition_met": False},
    )
    session.add_all([project, act, scene, beat, clip1, clip2])
    session.commit()

    from h3_studio.story.progress import record_approved_clip_progress

    record_approved_clip_progress(episode, clip2)
    assert set(beat.progress_json["completed_events"]) == {"a", "b"}
    assert beat.progress_json["accepted_clip_count"] == 2
