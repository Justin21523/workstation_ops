"""Turn expansion (pure): one ClipSpec -> speaking-turn Clips, one voice each.

turn_split: consecutive lines of the same speaker stay together, a change of speaker starts a new Clip.
duration_split: a single speaker's block longer than 141 frames is cut at sentence, then clause, punctuation.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from h3_studio.planning.h3_prompt_v3.compiler import CONTEXT_LEAD, FPS, MAX_FRAMES, V31Error, parse_vocal_events, plan_frames


_CONJ_SPLIT_RE = re.compile(
    r"\s+(?=(?:and|but|or|that|which|who|when|while|because|so)\b)",
    re.I,
)
_CLAUSE_BREAK_LEAD = frozenset({
    "because", "since", "while", "when", "where", "although", "though",
    "unless", "until", "before", "after", "and", "but", "or", "so",
    "for", "in", "on", "at", "to", "from", "with", "about",
    "that", "which", "who",
})


def _fits(
    turns: list[dict],
    events: int,
    *,
    context_frames: int = 22,
    max_total_frames: int | None = None,
) -> bool:
    if max_total_frames is None:
        return not plan_frames(turns, "START", 124, context_frames, events)["over_length"]
    info = plan_frames(turns, "CONTINUE", 124, context_frames, events, CONTEXT_LEAD)
    return not info["over_length"] and info["frames"] <= max_total_frames


def _pieces(text: str, pattern: str) -> list[str]:
    return [p.strip() for p in re.split(pattern, text) if p.strip()]


def _split_long_clause(
    clause: str,
    turn: dict,
    events: int,
    *,
    context_frames: int,
    max_total_frames: int | None,
) -> list[str]:
    if _fits([{**turn, "text": clause}], events, context_frames=context_frames, max_total_frames=max_total_frames):
        return [clause]
    if max_total_frames is None:
        raise V31Error("DIALOGUE_UNSPLITTABLE", f"no punctuation to split: {clause!r}")
    sub = _pieces(clause, _CONJ_SPLIT_RE.pattern)
    if len(sub) > 1:
        merged: list[str] = []
        for part in sub:
            if merged and _fits(
                [{**turn, "text": f"{merged[-1]} {part}"}],
                events,
                context_frames=context_frames,
                max_total_frames=max_total_frames,
            ):
                merged[-1] = f"{merged[-1]} {part}"
            elif _fits(
                [{**turn, "text": part}],
                events,
                context_frames=context_frames,
                max_total_frames=max_total_frames,
            ):
                merged.append(part)
            else:
                merged.extend(_split_by_words(part, turn, events, context_frames=context_frames, max_total_frames=max_total_frames))
        return merged
    raise V31Error("DIALOGUE_UNSPLITTABLE", f"no punctuation or conjunction to split: {clause!r}")


def _choose_balanced_split(
    words: list[str],
    turn: dict,
    events: int,
    *,
    context_frames: int,
    max_total_frames: int | None,
) -> int | None:
    """Pick a balanced word split index k avoiding 1-2 word orphan edges and favoring clause leads."""
    n = len(words)
    if n < 5:
        return None
    min_side = 3 if n >= 6 else 2
    best: tuple[int, int] | None = None
    for k in range(min_side, n - min_side + 1):
        left = " ".join(words[:k])
        right = " ".join(words[k:])
        if not (
            _fits([{**turn, "text": left}], events, context_frames=context_frames, max_total_frames=max_total_frames)
            and _fits([{**turn, "text": right}], events, context_frames=context_frames, max_total_frames=max_total_frames)
        ):
            continue
        bonus = 0
        if words[k - 1].endswith((",", ";", ":", "—")):
            bonus = 3
        elif words[k].lower().strip("\"'(") in _CLAUSE_BREAK_LEAD:
            bonus = 2
        score = abs(k - (n - k)) - bonus * 2
        if best is None or score < best[0]:
            best = (score, k)
    return best[1] if best is not None else None


def _rebalance_orphan_pieces(
    pieces: list[str],
    turn: dict,
    events: int,
    *,
    context_frames: int,
    max_total_frames: int | None,
) -> list[str]:
    """Prevent 1-2 word orphan splits inside an over-budget sentence by merging or rebalancing neighbors."""
    cur = list(pieces)
    changed = True
    while changed and len(cur) >= 2:
        changed = False
        for i in range(len(cur) - 1):
            a, b = cur[i], cur[i + 1]
            na, nb = len(a.split()), len(b.split())
            if na > 2 and nb > 2:
                continue
            combined = f"{a} {b}"
            if _fits([{**turn, "text": combined}], events, context_frames=context_frames, max_total_frames=max_total_frames):
                cur[i:i + 2] = [combined]
                changed = True
                break
            words = combined.split()
            k = _choose_balanced_split(
                words, turn, events, context_frames=context_frames, max_total_frames=max_total_frames
            )
            if k is not None:
                left, right = " ".join(words[:k]), " ".join(words[k:])
                if (left, right) != (a, b):
                    cur[i:i + 2] = [left, right]
                    changed = True
                    break
    return cur


def _split_by_words(
    clause: str,
    turn: dict,
    events: int,
    *,
    context_frames: int,
    max_total_frames: int | None,
) -> list[str]:
    words = clause.split()
    out: list[str] = []
    cur: list[str] = []
    for w in words:
        cand = " ".join([*cur, w])
        if cur and not _fits([{**turn, "text": cand}], events, context_frames=context_frames, max_total_frames=max_total_frames):
            out.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        out.append(" ".join(cur))
    if len(out) >= 2 and any(len(c.split()) <= 2 for c in out):
        k = _choose_balanced_split(words, turn, events, context_frames=context_frames, max_total_frames=max_total_frames)
        if k is not None:
            return [" ".join(words[:k]), " ".join(words[k:])]
        return _rebalance_orphan_pieces(out, turn, events, context_frames=context_frames, max_total_frames=max_total_frames)
    return out


def _split_turn(
    turn: dict,
    events: int = 0,
    *,
    context_frames: int = 22,
    max_total_frames: int | None = None,
) -> list[dict]:
    """Sentence-first packing of turns; avoids comma breaks unless a single sentence exceeds budget."""
    if _fits([turn], events, context_frames=context_frames, max_total_frames=max_total_frames):
        return [turn]
    sentence_groups: list[list[str]] = []
    for sentence in _pieces(turn["text"], r"(?<=[.!?…])\s+"):
        if _fits([{**turn, "text": sentence}], events, context_frames=context_frames, max_total_frames=max_total_frames):
            sentence_groups.append([sentence])
            continue
        clauses = _pieces(sentence, r"(?<=[,;:—])\s*")
        # Split oversize clauses at conjunctions cleanly before grouping so we avoid comma orphans
        normalized_clauses: list[str] = []
        for cl in clauses:
            normalized_clauses.extend(
                _split_long_clause(cl, turn, events, context_frames=context_frames, max_total_frames=max_total_frames)
            )
        sentence_groups.append(normalized_clauses)

    # Pack whole-sentence groups first; only pack sub-clauses within the same over-budget sentence
    packed: list[str] = []
    for group in sentence_groups:
        if len(group) == 1:
            sent = group[0]
            if packed and _fits(
                [{**turn, "text": f"{packed[-1]} {sent}"}],
                events,
                context_frames=context_frames,
                max_total_frames=max_total_frames,
            ):
                packed[-1] = f"{packed[-1]} {sent}"
            else:
                packed.append(sent)
        else:
            sub_packed: list[str] = []
            for cl in group:
                if sub_packed and _fits(
                    [{**turn, "text": f"{sub_packed[-1]} {cl}"}],
                    events,
                    context_frames=context_frames,
                    max_total_frames=max_total_frames,
                ):
                    sub_packed[-1] = f"{sub_packed[-1]} {cl}"
                else:
                    sub_packed.append(cl)
            sub_packed = _rebalance_orphan_pieces(
                sub_packed, turn, events, context_frames=context_frames, max_total_frames=max_total_frames
            )
            packed.extend(sub_packed)
    return [{**turn, "text": text} for text in packed]


DEFAULT_SWITCH = "short"   # H3-3b4 comparison: 5-frame context beat the 22/5 join and the cut


def resolve_switch(mode: str | None, words: int) -> str:
    """How a change of speaker is joined: "legacy" (22 picture / 5 sound), "short" (5 / 5) or "start" (cut)."""
    mode = mode or "auto"
    return DEFAULT_SWITCH if mode == "auto" else mode


def expand_spec(
    spec: dict,
    characters: list[dict],
    switch_mode: str | None = None,
    *,
    context_frames: int = 22,
    max_total_frames: int | None = None,
) -> list[dict[str, Any]]:
    """Return [{spec, role, speaker_key, estimated_frames, reason}]; a single fitting speaker gives one segment."""
    turns = sorted(spec.get("dialogue_turns") or [], key=lambda t: t.get("order", 0))
    present = list(spec.get("present_subject_keys") or [b["speaker_key"] for b in spec.get("bindings") or []])
    events = parse_vocal_events(list(spec.get("intentional_vocal_events") or []), characters, present)
    units: list[dict] = []
    for turn in turns:
        if units and units[-1]["speaker"] == turn["speaker_key"]:
            units[-1]["turns"].append(turn)
        else:
            units.append({"speaker": turn["speaker_key"], "turns": [turn], "events": []})
    for event in events:
        own = [u for u in units if u["speaker"] == event["speaker_key"]]
        if own:
            (own[-1] if event["after"] else own[0])["events"].append(event)
        else:
            unit = {"speaker": event["speaker_key"], "turns": [], "events": [event]}
            units.insert(len(units) if event["after"] else 0, unit)

    chunks: list[dict] = []
    for unit in units:
        pending: list[dict] = []
        first = True
        unit_events = len(unit["events"])
        split_turns = [
            piece
            for idx, t in enumerate(unit["turns"])
            for piece in _split_turn(
                t,
                unit_events if idx == 0 else 0,
                context_frames=context_frames,
                max_total_frames=max_total_frames,
            )
        ]
        for turn in split_turns:
            ev_count = unit_events if first else 0
            if pending and not _fits(
                pending + [turn],
                ev_count,
                context_frames=context_frames,
                max_total_frames=max_total_frames,
            ):
                chunks.append({"speaker": unit["speaker"], "turns": pending, "events": unit["events"] if first else [],
                               "reason": "duration_split"})
                pending, first = [], False
            pending.append(turn)
        chunks.append({"speaker": unit["speaker"], "turns": pending, "events": unit["events"] if first else [],
                       "reason": "duration_split" if not first else "turn_split"})
    if len(chunks) <= 1:
        frame_ctx = 0 if max_total_frames is not None else context_frames
        return [{"spec": spec, "role": "INHERIT", "speaker_key": chunks[0]["speaker"] if chunks else None,
                 "estimated_frames": plan_frames(turns, "START", 124, frame_ctx, len(events))["frames"], "reason": "single"}]

    char_names = {c["speaker_key"]: c["name"] for c in characters if "name" in c}
    present_names = " and ".join(char_names.get(k, k) for k in present) or "Characters"
    segments = []
    for index, chunk in enumerate(chunks):
        if index == 0:
            role = "INHERIT"
        elif spec.get("shot_plan") == "cut":
            role = "START"
        elif chunks[index - 1]["speaker"] == chunk["speaker"]:
            role = "CONTINUE"
        else:
            words = sum(len(t["text"].split()) for t in chunk["turns"])
            role = "START" if resolve_switch(switch_mode, words) == "start" else "SPEAKER_FIX"
        part = copy.deepcopy(spec)
        part.pop("speech_contract", None)
        if part.get("shot_plan") in ("cut", "split", "continuous_two_shot"):
            part["shot_plan"] = None
        part["dialogue_turns"] = [{**t, "order": i, "interrupts_turn_order": None} for i, t in enumerate(chunk["turns"], 1)]
        part["intentional_vocal_events"] = [e["text"] for e in chunk["events"]]
        part["first_speaker"] = part["last_speaker"] = chunk["speaker"] if chunk["turns"] else None
        if index >= 1:
            spk_name = char_names.get(chunk["speaker"] or "", "")
            if spk_name and len(present) > 1:
                part["actions"] = f"{spk_name} holds natural engagement with the others in the scene."
            else:
                part["actions"] = f"{present_names} hold natural continuous posture in frame."
        next_same = index + 1 < len(chunks) and chunks[index + 1]["speaker"] == chunk["speaker"] and bool(chunk["turns"])
        if next_same:
            part["continuation_next_same_speaker"] = True
        else:
            part.pop("continuation_next_same_speaker", None)
        ending = part.get("planned_ending_state")
        if ending:
            ending.setdefault("speaker_boundary", {}).update(
                first_speaker=part["first_speaker"], last_speaker=part["last_speaker"])
        seg_mode = "START" if role == "START" or (index == 0 and max_total_frames is not None) else "CONTINUE"
        seg_ctx = 0 if seg_mode == "START" else context_frames
        frames = plan_frames(
            part["dialogue_turns"],
            seg_mode,
            124,
            seg_ctx,
            len(chunk["events"]),
            CONTEXT_LEAD if seg_mode == "CONTINUE" else 0.0,
        )
        max_allowed = max_total_frames if max_total_frames is not None else (MAX_FRAMES + context_frames)
        segments.append({"spec": part, "role": role, "speaker_key": chunk["speaker"], "estimated_frames": frames["frames"],
                         "estimated_new_seconds": round((frames["frames"] - seg_ctx) / FPS, 3),
                         "reason": chunk["reason"] if frames["frames"] <= max_allowed else "over_length"})
    return segments
