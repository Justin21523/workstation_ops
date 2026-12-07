"""Generic dirty-format script & ClipSpec dialogue sanitizer.

Pure string/dict normalization: strips inline stage directions ((...), [...], *...*) and
nonverbal vocal cues from dialogue turns, filters third-person Narrator turns, routes
acting prose to actions/performance_intent, and routes vocal cues to intentional_vocal_events
without altering genuine spoken dialogue words (including foreign-language phrases).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from h3_studio.planning.h3_prompt_v3.compiler import NEGATION, PLANNING, SPEECH_VERB, VOCAL_EVENTS

_VOCAL_WORD = {
    "laugh": "laughs",
    "gasp": "gasps",
    "sigh": "sighs",
    "exclaim": "exclaims",
}

_NARRATOR_RE = re.compile(
    r"^(?:the\s+)?(?:narrator|narration|voice[\s_-]*over|v\.?o\.?|storyteller|caption|stage\s*directions?)(?:\s*\(.*\))?$",
    re.I,
)

# Inline stage direction delimiters: (...), [...], *...*
_ANNOTATION_RE = re.compile(r"\(([^()\n]+)\)|\[([^\[\]\n]+)\]|\*([^*\n]+)\*")

_META_STAGE_RE = re.compile(
    r"^(?:cont'?d|continued|continuing(?:\s+the\s+monologue)?|v\.?o\.?|o\.?s\.?|o\.?c\.?|beat|pause|aside|to\s+\w+)$",
    re.I,
)


def is_narrator_speaker(speaker_raw: str) -> bool:
    cleaned = re.sub(r"[\s:*_#-]+$", "", re.sub(r"^[\s:*_#-]+", "", str(speaker_raw or "")))
    return bool(_NARRATOR_RE.match(cleaned.strip()))


def strip_negations_for_positive_prose(text: str) -> str:
    """Drop sentences containing H3-prohibited negative/planning words for compiler fields."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|;\s*", text or "") if s.strip(" .;")]
    kept = [
        s for s in sentences
        if not NEGATION.search(s) and not PLANNING.search(s)
    ]
    return " ".join(s if s.endswith((".", "!", "?")) else f"{s}." for s in kept)


def resolve_speaker_keys(
    speaker_raw: str,
    characters: Sequence[Mapping[str, Any]],
) -> list[str]:
    """Resolve display names, character_ids, or joint tags like 'LUCA & ALBERTO' -> [speaker_key, ...]."""
    raw = str(speaker_raw or "").strip()
    if not raw or is_narrator_speaker(raw):
        return []
    # Strip screenwriting parenthetical suffixes like "LUCA (CONT'D)" or "MARTA (V.O.)"
    base = re.sub(r"\s*\([^)]*\)\s*", " ", raw).strip()
    base = re.sub(r"[:*#_]+", "", base).strip()

    key_map: dict[str, str] = {}
    for ch in characters:
        sk = str(ch["speaker_key"]).strip()
        for alias in (sk, str(ch.get("character_id") or ""), str(ch.get("name") or ch.get("display_name") or "")):
            a = alias.strip().casefold()
            if a:
                key_map[a] = sk

    if base.casefold() in key_map:
        return [key_map[base.casefold()]]

    # Joint/multiple speakers e.g. "Luca & Alberto", "Luca and Marta", "s1, s2"
    parts = [p.strip() for p in re.split(r"\s*(?:&|and|/|,|\+)\s*", base, flags=re.I) if p.strip()]
    resolved: list[str] = []
    for part in parts:
        sk = key_map.get(part.casefold())
        if sk and sk not in resolved:
            resolved.append(sk)
    if resolved:
        return resolved

    # Fallback substring token match against character display names
    for ch in characters:
        sk = str(ch["speaker_key"]).strip()
        name = str(ch.get("name") or ch.get("display_name") or "").strip()
        if name and re.search(rf"\b{re.escape(name)}\b", base, re.I) and sk not in resolved:
            resolved.append(sk)
    return resolved


def _action_phrase_from_direction(direction: str, speaker_name: str) -> str:
    """Convert an inline stage direction to visual non-speech prose usable by compiler.py."""
    cleaned = direction.strip().strip(".,;:")
    if not cleaned or _META_STAGE_RE.match(cleaned):
        return ""
    if NEGATION.search(cleaned) or PLANNING.search(cleaned):
        return ""
    # If clause mixes speech verb + physical clause ("whispers nervously, looking over his shoulder"),
    # keep physical clauses so compiler._clean(speech=True) does not drop the entire sentence.
    clauses = [c.strip() for c in cleaned.split(",") if c.strip()]
    physical = [c for c in clauses if not SPEECH_VERB.search(c) and not NEGATION.search(c)]
    if not physical:
        return ""
    body = ", ".join(physical)
    if re.match(r"^(?:he|she|they)\b", body, re.I):
        return f"{speaker_name} {re.sub(r'^(?:he|she|they)\s+', '', body, flags=re.I)}."
    if body.lower().startswith(speaker_name.lower()):
        return f"{body}."
    # Normalize "-ing" participle phrases ("looking over his shoulder" -> "is looking over his shoulder")
    first_word = body.split()[0].lower() if body.split() else ""
    if first_word.endswith("ing") and first_word not in {"reading"}:
        return f"{speaker_name} is {body[0].lower()}{body[1:]}."
    if first_word == "reading":
        return f"{speaker_name} reads closely."
    return f"{speaker_name} {body[0].lower()}{body[1:]}."


def strip_and_route_dirty_turn(
    text: str,
    *,
    speaker_name: str,
) -> tuple[str, list[str], list[str], list[str]]:
    """Strip inline stage cues & vocal tags from spoken dialogue.

    Returns (clean_spoken_text, vocal_events, performance_cues, visual_actions).
    """
    raw = str(text or "").strip()
    if not raw:
        return "", [], [], []

    vocal_events: list[str] = []
    performance_cues: list[str] = []
    visual_actions: list[str] = []

    matches = list(_ANNOTATION_RE.finditer(raw))
    if not matches:
        clean = re.sub(r"\s+", " ", raw).strip()
        return clean, [], [], []

    # Check if there is any spoken word AFTER a vocal cue
    pieces: list[str] = []
    last_end = 0
    for m in matches:
        inner = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        before_text = raw[: m.start()].strip()
        after_text = raw[m.end() :].strip()
        pieces.append(raw[last_end : m.start()])
        last_end = m.end()

        if not inner:
            continue

        matched_kinds = [k for k, (pat, _) in VOCAL_EVENTS.items() if re.search(pat, inner, re.I)]
        if len(matched_kinds) == 1 and not re.search(r"\b(?:monologue|note)\b", inner, re.I):
            kind = matched_kinds[0]
            word = _VOCAL_WORD[kind]
            is_after = bool(before_text) and not bool(after_text)
            ev = f"{speaker_name} {word}{' after' if is_after else ''}"
            if ev not in vocal_events:
                vocal_events.append(ev)
            continue

        if not _META_STAGE_RE.match(inner):
            performance_cues.append(inner)
            act = _action_phrase_from_direction(inner, speaker_name)
            if act and act not in visual_actions:
                visual_actions.append(act)

    pieces.append(raw[last_end:])
    clean = " ".join(p for p in pieces)
    clean = re.sub(r"\s+", " ", clean).strip()
    # Fix punctuation spacing created by stripping inline cues (e.g. "I remember!  Look" -> "I remember! Look")
    clean = re.sub(r"\s+([,.;!?])", r"\1", clean)
    clean = clean.strip()
    return clean, vocal_events, performance_cues, visual_actions


def sanitize_clip_payload(
    clip_dict: Mapping[str, Any],
    characters: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Deterministically clean one structured clip payload (turns, narrator lines, vocal events, actions)."""
    data = dict(clip_dict)
    char_by_key = {str(c["speaker_key"]): c for c in characters}
    valid_keys = list(char_by_key.keys())

    dropped_narrator: list[str] = []
    extracted_vocals: list[str] = list(data.get("intentional_vocal_events") or [])
    extracted_perf: list[str] = []
    extracted_actions: list[str] = []
    cleaned_turns: list[dict[str, Any]] = []
    present_keys: list[str] = []

    for sk in data.get("present_subject_keys") or []:
        for resolved in resolve_speaker_keys(str(sk), characters):
            if resolved in char_by_key and resolved not in present_keys:
                present_keys.append(resolved)

    raw_turns = sorted(data.get("dialogue_turns") or [], key=lambda t: int(t.get("order", 0)))
    for turn in raw_turns:
        t = dict(turn)
        raw_spk = str(t.get("speaker_key") or t.get("speaker") or "").strip()
        raw_text = str(t.get("text") or "").strip()
        if not raw_text:
            continue
        if is_narrator_speaker(raw_spk):
            dropped_narrator.append(raw_text)
            continue
        resolved = resolve_speaker_keys(raw_spk, characters)
        if not resolved:
            if len(present_keys) == 1:
                resolved = [present_keys[0]]
            elif valid_keys:
                dropped_narrator.append(f"[{raw_spk}] {raw_text}")
                continue
        for rk in resolved:
            if rk not in present_keys:
                present_keys.append(rk)
        primary_key = resolved[0]
        speaker_name = str(char_by_key[primary_key].get("name") or char_by_key[primary_key].get("display_name") or primary_key)

        clean_text, vocals, perfs, actions = strip_and_route_dirty_turn(
            raw_text, speaker_name=speaker_name
        )
        # Also normalize any stray events/cues already in performance_intent
        if t.get("performance_intent"):
            _, p_vocals, p_perfs, p_actions = strip_and_route_dirty_turn(
                str(t["performance_intent"]), speaker_name=speaker_name
            )
            vocals = list(dict.fromkeys([*vocals, *p_vocals]))
            for ap in p_actions:
                if ap not in actions:
                    actions.append(ap)
            if p_perfs:
                perfs = list(dict.fromkeys([*perfs, *p_perfs]))

        for ev in vocals:
            if ev not in extracted_vocals:
                extracted_vocals.append(ev)
        for p in perfs:
            if p not in extracted_perf:
                extracted_perf.append(p)
        for a in actions:
            if a not in extracted_actions:
                extracted_actions.append(a)

        if not clean_text:
            continue

        # Also clean inline stage/whisper directions -> delivery_intent when appropriate
        if not t.get("delivery_intent") and any("fast" in p.lower() or "urgent" in p.lower() or "breathless" in p.lower() for p in perfs):
            t["delivery_intent"] = "FAST_URGENT"
        elif not t.get("delivery_intent") and any("slow" in p.lower() or "soft" in p.lower() or "quiet" in p.lower() for p in perfs):
            t["delivery_intent"] = "SLOW_DELIBERATE"

        if perfs:
            existing_pi = str(t.get("performance_intent") or "").strip()
            joined = "; ".join(perfs)
            t["performance_intent"] = f"{existing_pi}; {joined}".strip("; ") if existing_pi and joined not in existing_pi else (existing_pi or joined)

        t["speaker_key"] = primary_key
        t["text"] = clean_text
        t.pop("speaker", None)
        t.setdefault("language", "English")
        cleaned_turns.append(t)

    # Re-index turns 1..N
    for idx, t in enumerate(cleaned_turns, 1):
        t["order"] = idx

    # Merge routed visual actions into actions field
    base_actions = strip_negations_for_positive_prose(str(data.get("actions") or ""))
    merged_actions = " ".join(p for p in [base_actions, *extracted_actions] if p).strip()
    if not merged_actions:
        if present_keys:
            names = " and ".join(str(char_by_key[k].get("name") or char_by_key[k].get("display_name") or k) for k in present_keys)
            merged_actions = f"{names} hold steady posture in frame."
        else:
            merged_actions = "Calm visual composition holds steady."
    data["actions"] = merged_actions

    # Sanitize other text fields against H3 negations / planning keywords
    for field, default_val in (
        ("purpose", "Advance the dramatic interaction."),
        ("story_intent", "Progress character dialogue and tension."),
        ("style", "Warm hand-crafted animated coastal film aesthetic."),
        ("continuity", "Keep character positioning and lighting coherent."),
        ("camera", "A medium shot holds steady."),
        ("audio", "Subtle natural room ambience."),
        ("ending_state", "Characters remain positioned steadily at rest."),
    ):
        cleaned_val = strip_negations_for_positive_prose(str(data.get(field) or ""))
        data[field] = cleaned_val or default_val

    # Validate intentional_vocal_events belong to present characters and are parseable
    valid_vocals: list[str] = []
    turn_speakers = list(dict.fromkeys(t["speaker_key"] for t in cleaned_turns))
    fallback_owner = turn_speakers[0] if len(turn_speakers) == 1 else (present_keys[0] if len(present_keys) == 1 else None)
    for ev in extracted_vocals:
        kinds = [k for k, (pat, _) in VOCAL_EVENTS.items() if re.search(pat, ev, re.I)]
        owners = [
            k for k in present_keys
            if re.search(rf"\b({re.escape(str(char_by_key[k].get('name') or char_by_key[k].get('display_name') or k))}|{re.escape(k)})\b", ev, re.I)
        ]
        if len(kinds) == 1 and not owners and fallback_owner is not None:
            owner_name = str(char_by_key[fallback_owner].get("name") or char_by_key[fallback_owner].get("display_name") or fallback_owner)
            ev = f"{owner_name} {_VOCAL_WORD[kinds[0]]}"
            owners = [fallback_owner]
        if len(kinds) == 1 and len(owners) == 1 and ev not in valid_vocals:
            valid_vocals.append(ev)

    if not present_keys and valid_keys:
        present_keys = [valid_keys[0]]

    data["dialogue_turns"] = cleaned_turns
    data["intentional_vocal_events"] = valid_vocals
    data["present_subject_keys"] = present_keys
    data["first_speaker"] = cleaned_turns[0]["speaker_key"] if cleaned_turns else None
    data["last_speaker"] = cleaned_turns[-1]["speaker_key"] if cleaned_turns else None

    audit = {
        "dropped_narrator_turns": dropped_narrator,
        "routed_vocal_events": valid_vocals,
        "routed_performance_cues": extracted_perf,
        "routed_visual_actions": extracted_actions,
        "clean_turn_count": len(cleaned_turns),
    }
    return data, audit
