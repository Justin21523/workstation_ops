"""LF2-R4T-F14-D2 -- PlanningService's proactive arc-trigger detection.

Unit-level proof that PlanningService._attach_dialogue_arc_plan_if_valid
correctly segments/validates a dialogue_arc_proposal attached to a
successfully-validated Clip, and -- critically -- that a structurally
INVALID proposal is discarded silently rather than blocking the otherwise-
valid single Clip it was attached to. No LLM/HTTP/DB involved.
"""

from __future__ import annotations

from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.planning.service import PlanningService
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding


def _spec() -> ClipSpec:
    return ClipSpec(
        purpose="advance",
        story_intent="a confrontation begins",
        style="cinematic",
        continuity="continuous",
        camera="medium two-shot",
        actions="Characters face each other.",
        audio="quiet ambience",
        ending_state="mid-conversation",
        bindings=(
            SpeakerBinding(
                speaker_key="s1", subject_index=1, character_label="A",
                subject_id="sa", entity_id="ea", audio_slot_index=1, picture_slot_indexes=(1,),
            ),
            SpeakerBinding(
                speaker_key="s2", subject_index=2, character_label="B",
                subject_id="sb", entity_id="eb", audio_slot_index=2, picture_slot_indexes=(2,),
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="Why did you not tell me?"),),
        first_speaker="s1",
        last_speaker="s1",
    )


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Test Episode",
        act_title="Act A",
        scene_title="Scene A",
        beat_title="Beat A",
        goal="reach an understanding",
        conflict="mutual mistrust",
        required_change="trust partially restored",
        valid_speakers=("s1", "s2"),
    )


def test_valid_arc_proposal_is_attached_as_dialogue_arc_plan() -> None:
    spec = _spec()
    object.__setattr__(
        spec,
        "_dialogue_arc_proposal",
        {
            "participants": ["s1", "s2"],
            "turns": [
                {"order": 1, "speaker_key": "s1", "text": "Why did you not tell me?", "semantic_point_id": "p1"},
                {"order": 2, "speaker_key": "s2", "text": "I was afraid you would blame yourself."},
            ],
            "must_complete_points": [{"point_id": "p1", "description": "confront", "mandatory": True}],
        },
    )
    evidence = PlanningService._attach_dialogue_arc_plan_if_valid(spec, _packet(), effective_footage=4.25)
    assert evidence is not None
    assert evidence["status"] == "ACCEPTED"
    arc_plan = getattr(spec, "_dialogue_arc_plan", None)
    assert isinstance(arc_plan, dict)
    assert evidence["segment_count"] == len(arc_plan["segments"])
    assert arc_plan["turns"][0]["text"] == "Why did you not tell me?"


def test_structurally_invalid_arc_proposal_is_discarded_not_blocking() -> None:
    """An arc proposal referencing an unknown speaker must never block the
    otherwise-valid Clip it was attached to -- the arc is discarded, spec
    stays a normal single Clip."""
    spec = _spec()
    object.__setattr__(
        spec,
        "_dialogue_arc_proposal",
        {
            "participants": ["s1", "s2"],
            "turns": [
                {"order": 1, "speaker_key": "s1", "text": "Why did you not tell me?"},
                {"order": 2, "speaker_key": "s9", "text": "An unbound speaker responds here."},
            ],
        },
    )
    evidence = PlanningService._attach_dialogue_arc_plan_if_valid(spec, _packet(), effective_footage=4.25)
    assert evidence is not None
    assert evidence["status"] == "DISCARDED"
    assert getattr(spec, "_dialogue_arc_plan", None) is None
    # The spec itself is untouched -- still a valid, normal single Clip.
    assert spec.dialogue_turns[0].text == "Why did you not tell me?"


def test_no_arc_proposal_present_is_a_silent_no_op() -> None:
    spec = _spec()
    evidence = PlanningService._attach_dialogue_arc_plan_if_valid(spec, _packet(), effective_footage=4.25)
    assert evidence is None
    assert getattr(spec, "_dialogue_arc_plan", None) is None


def test_missing_effective_footage_is_a_silent_no_op() -> None:
    spec = _spec()
    object.__setattr__(
        spec,
        "_dialogue_arc_proposal",
        {"participants": ["s1", "s2"], "turns": [
            {"order": 1, "speaker_key": "s1", "text": "One line here now."},
            {"order": 2, "speaker_key": "s2", "text": "Another line right there."},
        ]},
    )
    evidence = PlanningService._attach_dialogue_arc_plan_if_valid(spec, _packet(), effective_footage=None)
    assert evidence is None
    assert getattr(spec, "_dialogue_arc_plan", None) is None


def test_valid_turn_speaker_missing_from_participants_is_normalized() -> None:
    spec = _spec()
    object.__setattr__(spec, "_dialogue_arc_proposal", {"participants": ["s1"], "turns": [
        {"order": 1, "speaker_key": "s1", "text": "I need to say this."},
        {"order": 2, "speaker_key": "s2", "text": "Then say it plainly."},
    ]})
    evidence = PlanningService._attach_dialogue_arc_plan_if_valid(spec, _packet(), effective_footage=4.25)
    assert evidence and evidence["status"] == "ACCEPTED"
    assert evidence["participant_normalization"]["normalized_participants"] == ["s1", "s2"]
    assert spec._dialogue_arc_plan["participants"] == ["s1", "s2"]


def test_unknown_declared_participant_still_fails_closed() -> None:
    spec = _spec()
    object.__setattr__(spec, "_dialogue_arc_proposal", {"participants": ["s1", "s9"], "turns": [
        {"order": 1, "speaker_key": "s1", "text": "I need to say this."},
        {"order": 2, "speaker_key": "s2", "text": "Then say it plainly."},
    ]})
    evidence = PlanningService._attach_dialogue_arc_plan_if_valid(spec, _packet(), effective_footage=4.25)
    assert evidence == {"status": "DISCARDED", "reason": "DIALOGUE_ARC_PROPOSAL_UNPARSEABLE"}
