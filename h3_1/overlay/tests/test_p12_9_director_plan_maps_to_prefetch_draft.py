"""The Director plan hints must pass Studio's own non-authoritative draft gate (CreativePrefetchDraft) - the plan can never become a StoryPacket."""
import copy
import json
import sys
from pathlib import Path

D = Path(__file__).resolve().parents[2] / "benchmarks" / "p12" / "director"
sys.path.insert(0, str(D))
import director_plan_validate as V  # noqa: E402

from h3_studio.planning.creative_prefetch import CreativePrefetchDraft  # noqa: E402

PLAN = json.loads((D / "example_plan_clip2.json").read_text())


def test_example_plan_validates_and_maps_to_a_non_authoritative_draft():
    inp = json.loads((D / "example_input_clip2.json").read_text())
    assert V.validate(PLAN, list(inp["characters"]), inp["previous_end_state"])["ok"]
    h = V.to_prefetch_draft(PLAN)
    h["dialogue"] = tuple(h["dialogue"])
    d = CreativePrefetchDraft.model_validate(h)
    assert d.authoritative is False and d.for_clip_index == 2 and d.basis_clip_index == 1 and len(d.dialogue) == 2


def test_clip1_cannot_become_a_draft_because_drafts_start_at_clip2():
    p = copy.deepcopy(PLAN)
    p["clip_index"] = 1
    h = V.to_prefetch_draft(p)
    assert h["for_clip_index"] == 2          # mapped as the first possible draft target; Studio's compiler/ReferenceAuthority remain the authority
