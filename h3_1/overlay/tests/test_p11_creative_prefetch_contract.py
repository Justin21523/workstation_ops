from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from h3_studio.integrations.llm.profile_manifest import LLMProfileRegistry, LLMRole
from h3_studio.planning import creative_prefetch as cp
from h3_studio.planning.schemas import StoryPacket


def _draft(**kw) -> cp.CreativePrefetchDraft:
    base = dict(for_clip_index=4, basis_clip_index=3, creative_intent="Luca hesitates")
    return cp.CreativePrefetchDraft(**{**base, **kw})


def _evidence(**kw) -> cp.ApprovedEndingEvidence:
    base = dict(clip_index=3, canonical_candidate_id="cand-3", qc_passed=True,
                owner_approved=True, actual_ending_state={"speaker": "alberto"})
    return cp.ApprovedEndingEvidence(**{**base, **kw})


def test_draft_is_never_authoritative_nor_a_story_packet() -> None:
    d = _draft()
    assert d.authoritative is False
    assert not isinstance(d, StoryPacket)
    with pytest.raises(ValidationError):
        cp.CreativePrefetchDraft(authoritative=True, for_clip_index=4,
                                 basis_clip_index=3, creative_intent="x")


def test_basis_must_be_previous_clip() -> None:
    with pytest.raises(ValueError):
        _draft(basis_clip_index=1)


@pytest.mark.parametrize(
    "bad",
    [dict(qc_passed=False), dict(owner_approved=False), dict(clip_index=2),
     dict(actual_ending_state={})],
)
def test_unapproved_clip_n_cannot_finalize(bad: dict) -> None:
    with pytest.raises(cp.DraftNotFinalizable):
        cp.as_compiler_input(_draft(), _evidence(**bad))


def test_approved_clip_n_yields_hints_only() -> None:
    out = cp.as_compiler_input(_draft(), _evidence())
    assert out.authoritative is False
    assert out.actual_ending_state == {"speaker": "alberto"}
    assert out.draft_sha256 == _draft().content_sha256


def test_valid_json_and_fenced_json_parse_structured() -> None:
    payload = json.dumps({"creative_intent": "intent",
                          "dialogue": [{"speaker_hint": "luca", "text": "hi"}]})
    for raw in (payload, f"Here you go:\n```json\n{payload}\n```"):
        d = cp.parse_creative_draft(raw, for_clip_index=4, basis_clip_index=3)
        assert d.structured and d.dialogue[0].speaker_hint == "luca"


def test_unparseable_output_is_kept_as_text_only_draft() -> None:
    d = cp.parse_creative_draft("Luca walks in, nervous.", for_clip_index=4, basis_clip_index=3)
    assert d.structured is False and d.authoritative is False
    assert d.creative_intent.startswith("Luca walks")


def test_llm_authority_fields_in_json_are_rejected_not_accepted() -> None:
    payload = json.dumps({"creative_intent": "x", "canonical_write": True})
    d = cp.parse_creative_draft(payload, for_clip_index=4, basis_clip_index=3)
    assert d.structured is False  # extra=forbid -> falls back to text-only draft


def test_stale_when_clip_n_changed() -> None:
    assert cp.draft_status(_draft(), approved_ending_clip_index=None) is cp.PrefetchStatus.DRAFT
    assert cp.draft_status(_draft(), approved_ending_clip_index=2) is cp.PrefetchStatus.STALE


def test_creative_writer_profile_only_allows_creative_draft() -> None:
    m = LLMProfileRegistry.load_builtin().get(LLMRole.CREATIVE_WRITER)
    assert m.allowed_outputs == (cp.CREATIVE_DRAFT_CAPABILITY,)
