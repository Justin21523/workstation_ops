"""P12.14: opt-in Director planning entry (PlanningService.plan_with_director) - default-off, fail-closed, no leakage."""

from __future__ import annotations

import json
from types import SimpleNamespace as N

import pytest

from h3_studio.planning.creative_dialogue_director import CreativeDialogueProposal, creative_director_gate_evidence
from h3_studio.planning.service import PlanningService, PlanningServiceError

START, CONT = 124 / 24, 102 / 24
PROPOSAL = {
    "participants": ["s1", "s2"],
    "turns": [
        {"speaker_key": "s1", "text": "Where were you?", "delivery": "FAST", "semantic_point_id": "p1"},
        {"speaker_key": "s2", "text": "Out. Fishing.", "delivery": "HESITANT"},
        {"speaker_key": "s1", "text": "Marco says the boat never left, but Giulia heard the engine at dawn.", "semantic_point_id": "p2"},
        {"speaker_key": "s2", "text": "I was afraid. Yes, together.", "delivery": "SLOW", "semantic_point_id": "p3"},
    ],
    "must_complete_points": [{"point_id": f"p{i}", "description": "d", "mandatory": True} for i in (1, 2, 3)],
    "speculative_future": ["They walk to the harbor at first light"],
}


def _packet(footage):
    return N(speech_production_envelope={"effective_new_footage_sec": footage}, beat_execution_plan={"beat_id": "beat-1"}, progress={"remaining_clip_budget": 6})


class _Svc(PlanningService):
    seen: list

    async def plan(self, packet, creative_direction="", **kw):  # the ordinary planner is stubbed: this test is about the director layer
        self.seen.append(creative_direction)
        return N()


def _svc(enabled=True):
    s = _Svc(provider=None, director_planning_enabled=enabled)
    s.seen = []
    return s


@pytest.mark.asyncio
async def test_default_off_rejects_director_proposal_and_old_path_untouched():
    svc = _svc(enabled=False)
    with pytest.raises(PlanningServiceError, match="DIRECTOR_PLANNING_NOT_ENABLED"):
        await svc.plan_active(_packet(START), director_proposal=PROPOSAL)
    assert svc.seen == []                                      # the planner was never even called
    assert PlanningService(provider=None).director_planning_enabled is False


@pytest.mark.asyncio
async def test_opt_in_binds_arc_and_sidecar_to_the_existing_mechanism():
    svc = _svc()
    spec = await svc.plan_active(_packet(START), "mood: tense", director_proposal=PROPOSAL)
    arc = spec._dialogue_arc_plan
    assert arc["schema_version"] == "r4t-d2-arc-v1" and arc["segments"][0]["turns"][0]["text"] == "Where were you?"
    assert len(arc["segments"]) >= 4 and any(s["is_silent"] for s in arc["segments"]) is False
    sidecar = spec._creative_director_sidecar
    assert sidecar["speculative_future"]["status"] == "SPECULATIVE_NOT_CANON"
    assert creative_director_gate_evidence(spec) == {"creative_director": sidecar}
    ev = svc.last_planning_evidence["creative_director"]
    assert ev["status"] == "ACCEPTED" and ev["first_clip_kind"] == "START" and ev["segment_count"] == len(arc["segments"])


@pytest.mark.asyncio
async def test_planner_prompt_gets_only_this_clips_lines_no_future_leakage():
    svc = _svc()
    await svc.plan_with_director(_packet(START), "", director_proposal=PROPOSAL)
    prompt = svc.seen[0]
    assert "Where were you?" in prompt and "Out. Fishing." in prompt
    assert "Marco says" not in prompt and "I was afraid" not in prompt and "first light" not in prompt


@pytest.mark.asyncio
async def test_continue_footage_selects_continue_geometry():
    svc = _svc()
    spec = await svc.plan_with_director(_packet(CONT), "", director_proposal=PROPOSAL)
    assert spec._creative_director_sidecar["first_clip_kind"] == "CONTINUE"
    assert svc.last_planning_evidence["creative_director"]["first_clip_kind"] == "CONTINUE"


@pytest.mark.asyncio
@pytest.mark.parametrize("packet,proposal,code", [
    (_packet(None), PROPOSAL, "DIRECTOR_FOOTAGE_AUTHORITY_MISSING"),
    (_packet(3.0), PROPOSAL, "DIRECTOR_FOOTAGE_NOT_START_OR_CONTINUE"),
    (_packet(START), {"participants": ["s1"], "turns": []}, "DIRECTOR_PROPOSAL_SCHEMA_INVALID"),
    (_packet(START), {**PROPOSAL, "turns": [PROPOSAL["turns"][0], {"speaker_key": "ghost", "text": "boo"}]}, "DIRECTOR_ALLOCATION_REJECTED"),
    (_packet(START), {**PROPOSAL, "turns": [PROPOSAL["turns"][0], PROPOSAL["turns"][0]]}, "DIRECTOR_ALLOCATION_REJECTED"),
])
async def test_fail_closed_codes(packet, proposal, code):
    svc = _svc()
    with pytest.raises(PlanningServiceError, match=code):
        await svc.plan_with_director(packet, "", director_proposal=proposal)
    assert svc.seen == [] and svc.last_planning_evidence["creative_director"]["status"] == "REJECTED"


def test_gate_evidence_is_absent_for_ordinary_planning():
    assert creative_director_gate_evidence(N()) == {}
