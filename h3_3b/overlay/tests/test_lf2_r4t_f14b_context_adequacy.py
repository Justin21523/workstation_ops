"""LF2-R4T-F14-B -- PlannerContextAdequacyContract, relevance-aware
character/relationship selection, canonical current-state projection, and
the beat_execution duplication closure."""

from __future__ import annotations

from dataclasses import dataclass

from h3_studio.planning.context_adequacy import (
    ContextAuthorityLevel,
    ContextCategoryStatus,
    evaluate_context_adequacy,
)
from h3_studio.planning.schemas import StoryPacket
from h3_studio.story.pacing_authority import build_beat_execution_plan
from h3_studio.story.packet import _merge_story_state_ledgers, build_planner_input_payload


@dataclass(frozen=True)
class _FakeEvent:
    event_key: str
    title: str
    description: str = ""
    is_active: bool = True


@dataclass(frozen=True)
class _FakeBeat:
    id: str
    min_clip_budget: int
    target_clip_budget: int
    max_clip_budget: int
    events: tuple[_FakeEvent, ...] = ()
    exit_condition: str = ""


def _beat_plan() -> dict:
    beat = _FakeBeat(
        id="beat-a", min_clip_budget=3, target_clip_budget=4, max_clip_budget=6,
        events=(_FakeEvent(event_key="arrive", title="arrives at the harbor"),),
    )
    return build_beat_execution_plan(
        beat, accepted_clip_count=1, actual_events=(), actual_exit_condition_met=False,
    ).to_dict()


def _packet(**overrides: object) -> StoryPacket:
    values: dict[str, object] = {
        "episode_title": "F14-B Fixture",
        "act_title": "Act A", "scene_title": "Harbor Scene", "beat_title": "Arrival",
        "current_act": {"id": "act-a", "sequence_number": 1},
        "current_scene": {"id": "scene-a"},
        "current_beat": {
            "id": "beat-a", "sequence_number": 1, "beat_type": "DEVELOP",
            "required_events": [{"event_id": "arrive", "title": "arrives at the harbor"}],
            "min_clip_budget": 3, "target_clip_budget": 4, "max_clip_budget": 6,
            "exit_condition": "Luca decides to continue toward town",
        },
        "goal": "Arrive and take in the harbor",
        "conflict": "Hesitation before continuing",
        "required_change": "Move toward the town",
        "current_temporal_authority": {"time_of_day": "late golden hour", "lighting_phase": "golden hour"},
        "valid_speakers": ("luca", "alberto"),
        "clip_planning_envelope": {
            "act_id": "act-a", "scene_id": "scene-a", "beat_id": "beat-a",
            "temporal_transition_authorized": False,
            "current_temporal_state": {"time_of_day": "late golden hour", "lighting_phase": "golden hour"},
        },
        "beat_execution_plan": _beat_plan(),
        "progress": {"remaining_clip_budget": 3},
        "speech_production_envelope": {"effective_new_footage_sec": 4.25, "max_words": 12},
    }
    values.update(overrides)
    return StoryPacket.model_validate(values)


def _creative_context() -> dict:
    return {
        "schema_version": "1.0",
        "characters": {
            "luca": {"core_desire": "belong again"},
            "alberto": {"core_desire": "protect his crew"},
            "marco": {"core_desire": "collect the debt"},
            "giulia": {"core_desire": "run the harbor office"},
        },
        "relationships": [
            {"character_a": "luca", "character_b": "alberto", "current_tension": "trust is fragile"},
            {"character_a": "luca", "character_b": "marco", "current_tension": "the debt"},
            {"character_a": "giulia", "character_b": "marco", "relationship_state": "acquaintances"},
        ],
    }


def test_relevance_filter_excludes_unconnected_character_and_includes_offscreen_via_relationship() -> None:
    packet = _packet(creative_director_context=_creative_context())
    payload = build_planner_input_payload(packet, creative_direction="")
    characters = payload["creative_authority"]["characters_relationships_world"]["characters"]
    # Present: luca, alberto (valid_speakers). marco is offscreen but linked
    # to luca by an authored relationship edge, so he is CONTEXT_RELEVANT.
    # giulia is connected only to marco (never to a present character), so
    # she must be excluded.
    assert set(characters.keys()) == {"luca", "alberto", "marco"}


def test_relationship_selection_is_relevance_based_not_positional() -> None:
    packet = _packet(creative_director_context=_creative_context())
    payload = build_planner_input_payload(packet, creative_direction="")
    relationships = payload["creative_authority"]["characters_relationships_world"]["relationships"]
    pairs = {(item["character_a"], item["character_b"]) for item in relationships}
    assert pairs == {("luca", "alberto"), ("luca", "marco")}
    assert ("giulia", "marco") not in pairs


def test_canonical_current_state_projects_over_authored_baseline() -> None:
    # LF2-R4T-F14-B3-3: character knowledge and relationship current-state
    # now source exclusively from StoryMemory (packet.story_memory), not
    # the ledger's plain knowledge/relationship_states fields -- see the
    # F14-B3-3 acceptance report sec. 15 for the confirmed duplication this
    # removed. Physical fields (emotional_state/pose/gaze/location) still
    # come from story_state_ledgers, which has no other source for them.
    ledgers = {
        "character_states": [
            {"entity_key": "luca", "emotional_state": "tense beneath the calm"},
        ],
    }
    story_memory = {
        "character_knowledge": {
            "luca": [{"epistemic_status": "WAS_TOLD", "fact_summary": "Marco is in town"}],
        },
        "relationship_state": {
            "alberto:luca": {"current_tension": "Alberto noticed Luca flinch"},
        },
    }
    packet = _packet(
        creative_director_context=_creative_context(),
        story_state_ledgers=ledgers,
        story_memory=story_memory,
    )
    payload = build_planner_input_payload(packet, creative_direction="")
    characters = payload["creative_authority"]["characters_relationships_world"]["characters"]
    assert characters["luca"]["canonical_current_state"]["emotional_state"] == "tense beneath the calm"
    assert characters["luca"]["canonical_current_state"]["knowledge"] == [
        {"epistemic_status": "WAS_TOLD", "fact_summary": "Marco is in town"}
    ]
    relationships = payload["creative_authority"]["characters_relationships_world"]["relationships"]
    luca_alberto = next(
        item for item in relationships
        if {item["character_a"], item["character_b"]} == {"luca", "alberto"}
    )
    assert luca_alberto["canonical_current_state"]["current_tension"] == "Alberto noticed Luca flinch"


def test_beat_execution_has_single_canonical_representation_no_legacy_plan_key() -> None:
    packet = _packet()
    payload = build_planner_input_payload(packet, creative_direction="")
    assert "plan" not in payload["beat_execution"]
    # The flattened fields (what CLIP_SPEC_SYSTEM_PROMPT and
    # test_lf2_r4t_f6_contracts.py reference by name) must still be present.
    assert "reserved_events_for_future_clips" in payload["beat_execution"]
    assert "allowed_events_this_clip" in payload["beat_execution"]


def test_context_adequacy_reports_missing_mandatory_category_without_blocking() -> None:
    packet = _packet(speech_production_envelope={})
    payload = build_planner_input_payload(packet, creative_direction="")
    contract = evaluate_context_adequacy(packet, payload)
    assert "speech_production_envelope" in contract.mandatory_missing
    # Observability only in F14-B -- see planning/service.py comment. The
    # contract itself still correctly classifies the category as blocking-
    # eligible even though the service does not act on it yet.
    assert contract.is_blocking is True


def test_context_adequacy_marks_first_clip_previous_ending_not_applicable() -> None:
    packet = _packet(clip_index=1)
    payload = build_planner_input_payload(packet, creative_direction="")
    contract = evaluate_context_adequacy(packet, payload)
    entry = next(item for item in contract.categories if item.category == "previous_approved_actual_ending")
    assert entry.status == ContextCategoryStatus.NOT_APPLICABLE
    assert entry.authority_level == ContextAuthorityLevel.MANDATORY_PRODUCTION_AUTHORITY


# LF2-R4T-F14-B2: entity identity is now resolved through the ledger
# entry's own approving Candidate's locked SpeakerBinding evidence (see
# story/packet.py::_ledger_entry_identity_resolver /
# tests/test_lf2_r4t_f14b2_identity_alignment.py) -- a fixture must supply
# that evidence for its entity keys to resolve, matching real production.
class _FakeCandidate:
    def __init__(self, bindings: list[dict]) -> None:
        self.clip_spec_json = {"bindings": bindings}


_STABLE_BINDINGS = [
    {"speaker_key": "luca", "subject_index": 1, "character_label": "luca",
     "entity_key": "luca", "audio_slot_index": 1, "picture_slot_indexes": [1]},
    {"speaker_key": "alberto", "subject_index": 2, "character_label": "alberto",
     "entity_key": "alberto", "audio_slot_index": 2, "picture_slot_indexes": [2]},
    {"speaker_key": "giulia", "subject_index": 3, "character_label": "giulia",
     "entity_key": "giulia", "audio_slot_index": 3, "picture_slot_indexes": [3]},
]


class _FakeLedgerEntry:
    def __init__(self, clip_index: int, normalized_ledgers: dict) -> None:
        self.clip_index = clip_index
        self.context_json = {"normalized_ledgers": normalized_ledgers}
        self.candidate = _FakeCandidate(_STABLE_BINDINGS)


def test_merge_story_state_ledgers_accumulates_across_clips_last_write_wins() -> None:
    entries = [
        _FakeLedgerEntry(3, {
            "character_states": [{"entity_key": "luca", "location": "pier"}],
            "relationship_states": [{"entity_a": "luca", "entity_b": "alberto", "trust": "warming"}],
        }),
        _FakeLedgerEntry(4, {
            "character_states": [{"entity_key": "giulia", "location": "office"}],
            "relationship_states": [],
        }),
    ]
    merged = _merge_story_state_ledgers(entries)
    keys = {item["entity_key"] for item in merged["character_states"]}
    # Clip 4's ledger did not mention luca/alberto -- their state from Clip 3
    # must still be present (the F14-A-traced "recency vs relevance" gap).
    assert keys == {"luca", "giulia"}
    assert len(merged["relationship_states"]) == 1
    assert merged["relationship_states"][0]["trust"] == "warming"


def test_merge_story_state_ledgers_last_write_wins_on_conflicting_entity() -> None:
    entries = [
        _FakeLedgerEntry(3, {"character_states": [{"entity_key": "luca", "emotional_state": "guarded"}]}),
        _FakeLedgerEntry(5, {"character_states": [{"entity_key": "luca", "emotional_state": "relieved"}]}),
    ]
    merged = _merge_story_state_ledgers(entries)
    assert len(merged["character_states"]) == 1
    assert merged["character_states"][0]["emotional_state"] == "relieved"
