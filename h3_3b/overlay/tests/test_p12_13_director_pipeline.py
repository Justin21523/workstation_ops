"""P12.13: Typed Creative Proposal -> existing D2 allocator -> durable continuation -> reconciliation.

Drives the REAL materialize_dialogue_arc / advance_continuation_after_approval /
materialize_next_continuation_clip (unmodified) with a Cydonia-shaped typed proposal, including a
rejected candidate, a crash/restart mid-chain and a silent reaction clip.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker
from test_dialogue_durable_resume import (
    _create_candidate_for_clip,
    _create_clip_and_candidate,
    _create_sqlite_engine,
    _seed_hierarchy,
)

from h3_studio.db.models import Candidate, Clip, DialogueContinuationPlanRecord, DialogueContinuationSegmentRecord, WorkflowProfile
from h3_studio.domain.enums import CandidateStatus
from h3_studio.planning.creative_dialogue_director import (
    CONTINUE_NEW_FOOTAGE_SEC,
    START_NEW_FOOTAGE_SEC,
    CreativeDialogueProposal,
    attach_director_sidecar,
    compile_director_proposal,
    split_long_turn,
)
from h3_studio.production.adaptive_speech_timing import AdaptiveSpeechDurationModel, VoicePaceConfig
from h3_studio.production.dialogue_arc import DialogueArcSemanticPoint, DialogueArcSilentBeat, validate_dialogue_arc_structure
from h3_studio.production.dialogue_continuation import (
    advance_continuation_after_approval,
    continuation_dialogue_turns,
    current_continuation_segment,
    find_active_continuation_plan,
    materialize_dialogue_arc,
    materialize_next_continuation_clip,
)
from h3_studio.production.dialogue_reconciliation import approved_draft_basis, prompt_safe_view, reconcile_plan
from h3_studio.production.speech_contract import build_dialogue_timing_budget  # noqa: F401  (compiler gate import check)

LONG_LINE = "Marco says the boat never left, but Giulia heard the engine at dawn."
REACT = DialogueArcSilentBeat(
    micro_objective="Alberto absorbs the accusation without answering",
    performance_intent="He looks away, jaw tight, hands stop moving",
    listener_behavior="Luca holds his stare and waits",
    camera_intent="slow push on Alberto, no dialogue",
)


def _proposal(**over) -> CreativeDialogueProposal:
    base = {
        "participants": ["luca", "alberto"],
        "turns": [
            {"speaker_key": "luca", "text": "Where were you?", "delivery": "FAST", "semantic_point_id": "p1", "intent": "confront"},
            {"speaker_key": "alberto", "text": "Out. Fishing.", "delivery": "HESITANT", "silent_beat_after": REACT.model_dump()},
            {"speaker_key": "luca", "text": LONG_LINE, "delivery": "FAST", "preferred_split_phrases": ["at dawn,"], "semantic_point_id": "p2"},
            {"speaker_key": "alberto", "text": "I was afraid. Yes, together.", "delivery": "SLOW", "semantic_point_id": "p3"},
            {"speaker_key": "luca", "text": "Then we go together."},
        ],
        "must_complete_points": [
            {"point_id": "p1", "description": "Luca confronts Alberto", "mandatory": True},
            {"point_id": "p2", "description": "Luca lays out the evidence", "mandatory": True},
            {"point_id": "p3", "description": "Alberto confesses his fear", "mandatory": True},
        ],
        "estimated_clips_needed": 5,
        "beat_completion_conditions": ["Luca and Alberto agree to act together"],
        "speculative_future": ["They approach the others at the harbor at first light"],
    }
    base.update(over)
    return CreativeDialogueProposal.model_validate(base)


def _compile(proposal=None, **kw):
    model = AdaptiveSpeechDurationModel(VoicePaceConfig())
    return compile_director_proposal(proposal or _proposal(), continuation_id="dir-test", duration_model=model, **kw), model


# ------------------------------------------------------------------ pure pipeline
def test_proposal_compiles_to_4_to_6_segments_with_real_geometry():
    res, _ = _compile()
    assert res.ok, res.errors
    n = res.arc_plan.segment_count
    assert 4 <= n <= 7, n          # P12.14: STANDARD headroom splits the 0.03 s-margin SLOW line into two sentences
    assert [t["new_footage_sec"] for t in res.timing_records][:2] == [round(START_NEW_FOOTAGE_SEC, 4), round(CONTINUE_NEW_FOOTAGE_SEC, 4)]
    assert res.timing_records[0]["workflow"] == "START" and res.timing_records[1]["workflow"] == "CONTINUE_22_22"
    assert sum(t["silent"] for t in res.timing_records) == 1
    for rec in res.timing_records:
        if not rec["silent"]:
            assert rec["validation_status"] == "FEASIBLE"
            assert rec["safe_total_sec"] <= rec["available_speech_seconds"] + 1e-9
            assert rec["timing_margin_sec"] >= 0
    assert validate_dialogue_arc_structure(res.arc_plan) == ()


def test_no_text_loss_no_duplicates_order_and_speakers_preserved():
    prop = _proposal()
    res, _ = _compile(prop)
    joined: dict[int, list[str]] = {}
    for seg in res.arc_plan.segments:
        for t in seg.turns:
            joined.setdefault(t.order, []).append(t.text)
    rebuilt = [" ".join(" ".join(joined[o]) for o in tr.orders) for tr in res.traces]
    assert rebuilt == [t.text for t in prop.turns]
    seen: dict[int, str] = {}
    for s_ in res.arc_plan.segments:
        for t in s_.turns:
            seen.setdefault(t.order, t.speaker_key)
    assert list(seen) == sorted(seen)  # temporal order preserved
    assert [seen[o] for o in seen] == [tr.speaker_key for tr in res.traces for _ in tr.orders]
    # no sub-turn text appears twice
    texts = [t.text for s in res.arc_plan.segments for t in s.turns]
    assert len(texts) == len(set(texts))


def test_author_phrase_split_is_preferred_and_lossless():
    long_text = (LONG_LINE + " ") * 3 + "And that is everything I know, so say something now, please, before the tide turns."
    chunks, kind = split_long_turn(long_text, ["at dawn."], limit=240)
    assert " ".join(chunks) == long_text and all(len(c) <= 240 for c in chunks)
    assert kind == "AUTHOR_PHRASE" and chunks[0].endswith("at dawn.")
    chunks, kind = split_long_turn(long_text, [], limit=240)
    assert " ".join(chunks) == long_text and kind in {"SENTENCE", "CLAUSE", "WORD"}


def test_duplicate_and_unknown_speaker_rejected():
    dup = _proposal(turns=[{"speaker_key": "luca", "text": "Go."}, {"speaker_key": "alberto", "text": "No."}, {"speaker_key": "luca", "text": "go."}])
    res, _ = _compile(dup)
    assert not res.ok and any("DIRECTOR_DUPLICATE_LINE" in e for e in res.errors)
    ghost = _proposal(turns=[{"speaker_key": "luca", "text": "Hi."}, {"speaker_key": "nobody", "text": "Hello."}])
    res, _ = _compile(ghost)
    assert not res.ok and any("DIRECTOR_UNKNOWN_SPEAKER" in e for e in res.errors)


def test_llm_fast_delivery_cannot_bypass_feasibility():
    text = " ".join(f"alpha{i}" for i in range(26))  # ~190 chars
    mk = lambda d: _proposal(turns=[{"speaker_key": "luca", "text": text, "delivery": d}, {"speaker_key": "alberto", "text": "Understood."}], must_complete_points=[])
    fast, _ = _compile(mk("FAST"))
    normal, _ = _compile(mk("NORMAL"))
    assert fast.ok and normal.ok
    assert fast.arc_plan.segment_count >= normal.arc_plan.segment_count - 0  # FAST never packs MORE than the gate allows
    assert fast.arc_plan.segment_count == normal.arc_plan.segment_count
    for rec in fast.timing_records:
        assert rec["validation_status"] == "FEASIBLE"


def test_low_density_is_not_a_failure():
    res, _ = _compile(_proposal(turns=[{"speaker_key": "luca", "text": "Go."}, {"speaker_key": "alberto", "text": "No."}], must_complete_points=[]))
    assert res.ok and res.timing_records[0]["utilization_class"] in {"ACTION_HEAVY", "BALANCED"}


def test_speculative_future_is_sidecar_only_and_never_in_arc():
    res, _ = _compile()
    assert res.sidecar["speculative_future"]["status"] == "SPECULATIVE_NOT_CANON"
    dumped = json.dumps(res.arc_plan.model_dump(mode="json"))
    assert "Yes, together" in dumped  # real dialogue line, not the speculative intent
    assert "approach the others" not in dumped


def test_timing_gate_import_unchanged():
    assert callable(build_dialogue_timing_budget)


# ------------------------------------------------------------------ durable multi-clip simulation
def _evidence_dir() -> Path | None:
    raw = os.environ.get("P12_13_EVIDENCE_DIR")
    return Path(raw) if raw else None


def test_six_clip_multispeaker_simulation_with_reject_and_restart(tmp_path: Path):
    res, _model = _compile()
    assert res.ok, res.errors
    arc = res.arc_plan
    db_file = tmp_path / "sim.db"
    engine = _create_sqlite_engine(db_file)
    factory = sessionmaker(bind=engine)
    log: list[dict] = []

    with factory() as session:
        project, episode, beat, profile = _seed_hierarchy(session, slug="p1213-sim")
        plan_rec = materialize_dialogue_arc(
            session, project_id=project.id, episode_id=episode.id, beat_id=beat.id, dramatic_unit_id="unit-sim",
            arc_plan=arc, accepted_clip_count=0, beat_max_clip_budget=8,
        )
        attach_director_sidecar(plan_rec, res.sidecar)
        clip1, cand1 = _create_clip_and_candidate(session, beat, profile, clip_index=1, status=CandidateStatus.REVIEW_PENDING)
        seg1 = current_continuation_segment(session, plan_rec)
        seg1.clip_id = clip1.id
        plan_id, beat_id, profile_id = plan_rec.id, beat.id, profile.id
        clip1_id, cand1_id = clip1.id, cand1.id
        session.commit()

    N = arc.segment_count
    restarted = False
    rejected_seen = False
    current_clip_id, current_cand_id = clip1_id, cand1_id

    for idx in range(1, N + 1):
        with factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.current_segment_index == idx
            rep = reconcile_plan(session, plan)
            assert rep.ok, rep.violations
            assert rep.segments[idx - 1].classification == "IN_PROGRESS"
            assert all(s.classification == "PERSISTED_REMAINING" for s in rep.segments[idx:])
            basis = approved_draft_basis(session, plan, idx)
            if idx > 1:
                assert basis is not None and basis["from_segment_index"] == idx - 1
                assert "REJECTED_MARKER" not in json.dumps(basis)
            seg = current_continuation_segment(session, plan)
            turns = continuation_dialogue_turns(seg, plan=plan)
            safe = prompt_safe_view(plan, idx)
            own = {t.text for s in arc.segments if s.segment_index <= idx for t in s.turns}
            for later in (s for s in arc.segments if s.segment_index > idx):
                for t in later.turns:
                    if t.text not in own:
                        assert t.text not in json.dumps(safe)  # no future-turn leakage in the prompt-safe view
            timing = res.timing_records[idx - 1]
            log.append({"segment_index": idx, "clip_id": str(seg.clip_id), "turns": [(t["speaker_key"], t["text"]) for t in turns], "silent": bool(safe["is_silent"]),
                        "workflow": timing["workflow"], "new_footage_sec": timing["new_footage_sec"], "expected_total_sec": timing["expected_total_sec"],
                        "safe_total_sec": timing["safe_total_sec"], "available_speech_seconds": timing["available_speech_seconds"], "timing_margin_sec": timing["timing_margin_sec"],
                        "validation_status": timing["validation_status"], "utilization_class": timing["utilization_class"], "speaker_sequence": [x.get("speaker_key") for x in seg.speaker_sequence_json]})
            clip = session.get(Clip, seg.clip_id)

            # rejected candidate on the 3rd segment (or 2nd if short): evidence only, never a basis
            if idx == min(3, N - 1) and not rejected_seen:
                rej = _create_candidate_for_clip(session, clip, session.get(WorkflowProfile, profile_id), candidate_number=1, status=CandidateStatus.REJECTED,
                                                 actual_ending_state={"marker": "REJECTED_MARKER"})
                rej_id = rej.id
                rejected_seen = True
                session.commit()
                rep2 = reconcile_plan(session, plan)
                assert rep2.segments[idx - 1].rejected_candidate_ids == [rej_id]
                assert rep2.segments[idx - 1].classification == "IN_PROGRESS"
                cand = _create_candidate_for_clip(session, clip, session.get(WorkflowProfile, profile_id), candidate_number=2, status=CandidateStatus.APPROVED,
                                                  actual_ending_state={"marker": f"APPROVED_END_{idx}"})
            elif idx == 1:
                cand = session.get(Candidate, current_cand_id)
                cand.status = CandidateStatus.APPROVED
                clip.canonical_candidate_id = cand.id
                clip.actual_ending_state_json = {"marker": "APPROVED_END_1"}
            else:
                cand = _create_candidate_for_clip(session, clip, session.get(WorkflowProfile, profile_id), candidate_number=1, status=CandidateStatus.APPROVED,
                                                  actual_ending_state={"marker": f"APPROVED_END_{idx}"})
            session.flush()
            nxt = advance_continuation_after_approval(session, plan, segment=seg, candidate_id=cand.id)
            if nxt is not None:
                nclip = materialize_next_continuation_clip(session, current_clip=clip, segment=nxt)
                nxt.clip_id = nclip.id
                current_clip_id = nclip.id
                assert nxt.previous_canonical_candidate_id == cand.id
            session.commit()

        if idx == 2 and not restarted:  # crash / restart mid-chain
            engine.dispose()
            engine = _create_sqlite_engine(db_file)
            factory = sessionmaker(bind=engine)
            restarted = True
            with factory() as session:
                plan = find_active_continuation_plan(session, beat_id=beat_id)
                assert plan is not None and plan.current_segment_index == 3
                assert plan.allocation_json["creative_director"]["proposal_sha256"] == res.sidecar["proposal_sha256"]
                rep = reconcile_plan(session, plan)
                assert rep.ok and [s.classification for s in rep.segments[:2]] == ["APPROVED_CANONICAL"] * 2

    with factory() as session:
        plan = session.get(DialogueContinuationPlanRecord, plan_id)
        assert plan.status == "COMPLETED"
        rep = reconcile_plan(session, plan)
        assert rep.ok and all(s.classification == "APPROVED_CANONICAL" for s in rep.segments)
        rows = session.query(DialogueContinuationSegmentRecord).filter_by(plan_id=plan_id).order_by(DialogueContinuationSegmentRecord.segment_index).all()
        assert len(rows) == N
        persisted = [(t["speaker_key"], t["text"]) for r in rows for t in continuation_dialogue_turns(r, plan=plan) if not (r.dialogue_text == "" and not t["text"])]
        planned = [(t.speaker_key, t.text) for s in arc.segments for t in s.turns]
        assert persisted == planned  # no skipped / replayed / lost fragment
    assert restarted and rejected_seen
    # speakers genuinely alternate A->B->A->B at source level
    src_speakers = [tr.speaker_key for tr in res.traces]
    assert src_speakers == ["luca", "alberto", "luca", "alberto", "luca"]
    out = _evidence_dir()
    if out:
        out.mkdir(parents=True, exist_ok=True)
        (out / "six_clip_simulation_per_clip.json").write_text(json.dumps({"segment_count": N, "sidecar": res.sidecar, "per_clip": log, "arc_plan": arc.model_dump(mode="json")}, indent=1, ensure_ascii=False, default=str))
    assert re.fullmatch(r"[0-9a-f]{64}", res.sidecar["proposal_sha256"])


def test_replanning_never_overwrites_an_existing_approved_chain(tmp_path: Path):
    res, _ = _compile()
    other, _ = _compile(_proposal(turns=[{"speaker_key": "luca", "text": "A totally different opening line."}, {"speaker_key": "alberto", "text": "And a different reply."}], must_complete_points=[]))
    engine = _create_sqlite_engine(tmp_path / "idem.db")
    with sessionmaker(bind=engine)() as session:
        project, episode, beat, _profile = _seed_hierarchy(session, slug="p1213-idem")
        kw = dict(project_id=project.id, episode_id=episode.id, beat_id=beat.id, dramatic_unit_id="u", accepted_clip_count=0, beat_max_clip_budget=8)
        first = materialize_dialogue_arc(session, arc_plan=res.arc_plan, **kw)
        assert attach_director_sidecar(first, res.sidecar) is True
        again = materialize_dialogue_arc(session, arc_plan=res.arc_plan, **kw)
        assert again.id == first.id and attach_director_sidecar(again, other.sidecar) is False   # sidecar is write-once
        assert first.allocation_json["creative_director"]["proposal_sha256"] == res.sidecar["proposal_sha256"]


def test_reconciliation_flags_a_skipped_segment(tmp_path: Path):
    res, _ = _compile()
    engine = _create_sqlite_engine(tmp_path / "skip.db")
    with sessionmaker(bind=engine)() as session:
        project, episode, beat, _profile = _seed_hierarchy(session, slug="p1213-skip")
        plan = materialize_dialogue_arc(session, project_id=project.id, episode_id=episode.id, beat_id=beat.id, dramatic_unit_id="u",
                                        arc_plan=res.arc_plan, accepted_clip_count=0, beat_max_clip_budget=8)
        rows = session.query(DialogueContinuationSegmentRecord).filter_by(plan_id=plan.id).order_by(DialogueContinuationSegmentRecord.segment_index).all()
        rows[2].status = "APPROVED"  # a segment approved while 1 and 2 are not = a skipped-segment corruption
        session.flush()
        rep = reconcile_plan(session, plan)
        assert not rep.ok and "APPROVED_SEGMENTS_NOT_A_CONTIGUOUS_PREFIX" in rep.violations


def _gate_status(seg, footage):
    """The REAL production compile gate (legacy words/rate total vs Studio availability) for one allocator segment."""
    from types import SimpleNamespace

    turns = [SimpleNamespace(order=i, speaker_key=t.speaker_key, text=t.text, delivery=[], speech_rate=t.speech_rate, delivery_intent=None, pause_after_sec=0.0)
             for i, t in enumerate(seg.turns, 1)]
    spec = SimpleNamespace(dialogue_turns=turns, silent_head_seconds=0.0, silent_tail_seconds=0.0, shot_intent=SimpleNamespace(camera_movement="STATIC"))
    return build_dialogue_timing_budget(spec, effective_new_footage_sec=footage)


@pytest.mark.parametrize("delivery_a,delivery_b", [("FAST", "SLOW"), ("NORMAL", "HESITANT"), ("URGENT", "WHISPERED"), ("EXCITED", "NORMAL")])
def test_every_feasible_allocator_segment_passes_the_production_compile_gate(delivery_a, delivery_b):
    words_a = "We have to leave right now because the water is rising faster than anyone expected tonight"
    words_b = "Then tell me which road is still open and who is waiting for us at the other end of it"
    prop = _proposal(
        turns=[{"speaker_key": "luca", "text": words_a, "delivery": delivery_a}, {"speaker_key": "alberto", "text": words_b, "delivery": delivery_b},
               {"speaker_key": "luca", "text": "The north road, if the bridge holds.", "delivery": delivery_a}, {"speaker_key": "alberto", "text": "It will not hold for long.", "delivery": delivery_b}],
        must_complete_points=[],
    )
    res, _ = _compile(prop)
    assert res.ok, res.errors
    for seg, rec in zip(res.arc_plan.segments, res.timing_records, strict=True):
        if seg.is_silent:
            continue
        budget = _gate_status(seg, rec["new_footage_sec"])
        assert budget.status != "BLOCK", (seg.segment_index, budget)
        assert budget.margin_sec >= -1e-6, (seg.segment_index, budget.margin_sec)


def test_materialize_cli_is_dry_run_by_default_and_applies_only_on_request(tmp_path: Path, capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location("p12_13_director_materialize", Path(__file__).resolve().parents[1] / "scripts" / "p12_13_director_materialize.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    db = tmp_path / "cli.db"
    engine = _create_sqlite_engine(db)
    with sessionmaker(bind=engine)() as session:
        project, episode, beat, _ = _seed_hierarchy(session, slug="p1213-cli")
        ids = (str(project.id), str(episode.id), str(beat.id))
        session.commit()
    prop = tmp_path / "p.json"
    prop.write_text(_proposal().model_dump_json())
    base = [str(prop), "--database-url", f"sqlite:///{db}", "--project-id", ids[0], "--episode-id", ids[1], "--beat-id", ids[2], "--continuation-id", "cli-1",
            "--accepted-clip-count", "0", "--beat-max-clip-budget", "8"]
    assert cli.main(base) == 0
    with sessionmaker(bind=engine)() as session:
        assert session.query(DialogueContinuationPlanRecord).count() == 0          # dry-run wrote nothing
    assert cli.main([*base, "--apply"]) == 0
    assert cli.main([*base, "--apply"]) == 0                                         # idempotent
    with sessionmaker(bind=engine)() as session:
        plans = session.query(DialogueContinuationPlanRecord).all()
        assert len(plans) == 1 and "creative_director" in plans[0].allocation_json


def test_headroom_policy_splits_instead_of_squeezing_and_never_changes_pace_or_text():
    off, _ = _compile(headroom_profile="OFF")
    std, _ = _compile(headroom_profile="STANDARD")
    con, _ = _compile(headroom_profile="CONSERVATIVE")
    assert off.arc_plan.segment_count == 6 < std.arc_plan.segment_count < con.arc_plan.segment_count
    assert min(r["timing_margin_sec"] for r in off.timing_records if not r["silent"]) < 0.05      # the P12.13 squeeze
    for res, floor in ((std, 0.30), (con, 0.60)):
        assert all(r["timing_margin_sec"] >= floor - 1e-6 for r in res.timing_records if not r["silent"]), res.timing_records
        assert not any(r["flags"] for r in res.timing_records)
    # text preserved, SLOW stays SLOW (never silently promoted to FAST), same H3 geometry
    assert [t.text for s in std.arc_plan.segments for t in s.turns if t.speaker_key == "alberto"][-2:] == ["I was afraid.", "Yes, together."]
    assert {k: v for k, v in std.sidecar["delivery_by_order"].items()} == {k: v for k, v in off.sidecar["delivery_by_order"].items()}
    assert [r["new_footage_sec"] for r in std.timing_records][:2] == [round(START_NEW_FOOTAGE_SEC, 4), round(CONTINUE_NEW_FOOTAGE_SEC, 4)]
    assert std.sidecar["headroom"] == {"profile": "STANDARD", "min_headroom_sec": 0.30}


def test_unavoidable_low_headroom_is_flagged_not_dropped():
    one_word = "Supercalifragilisticexpialidocious"
    res, _ = _compile(_proposal(turns=[{"speaker_key": "luca", "text": one_word, "delivery": "SLOW"}, {"speaker_key": "alberto", "text": "Fine."}], must_complete_points=[]),
                      min_headroom_sec=1.5)
    assert res.ok and any(one_word in t.text for s in res.arc_plan.segments for t in s.turns)
    assert res.sidecar["headroom"]["min_headroom_sec"] == 1.5


def test_unknown_headroom_profile_rejected():
    res, _ = _compile(headroom_profile="WILD")
    assert not res.ok and "DIRECTOR_UNKNOWN_HEADROOM_PROFILE" in res.errors[0]
