"""Six-section Ref2VA prompt from an H3 ClipSpec, following MiniMax ref-en.txt (docs/official).

Numbering follows the episode's fixed roster, not speaking order (project decision; ref-en.txt line 278 numbers (Sx) by
speaking order instead): roster position k -> <Subject k>, (Sk), <Audio k>, ref_audios.ref_audio_{k-1}.
Free-text ClipSpec fields are rewritten, never copied blindly: negated sentences, planning prose and speech verbs are
removed, and every removal is recorded in the compile log.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

COMPILER_VERSION = "v3-proto-2"
FPS = 24
CONTINUE_CONTEXT_FRAMES = 22
MIN_FRAMES, MAX_FRAMES = 73, 141
SEC_PER_WORD, BREATH, HEAD, TAIL = 0.25, 0.4, 0.3, 1.0


@dataclass(frozen=True)
class Character:
    key: str                 # speaker key in the ClipSpec ("s1")
    name: str                # "Luca"
    possessive: str          # "his"
    appearance: str          # visible traits from the reference image
    screen_side: str         # "left" / "right" (episode default when the spec gives none)
    has_voice: bool = True


NEGATION = re.compile(r"\b(no|not|never|none|nothing|nobody|without|avoid|cannot|can't|don't|doesn't|isn't|aren't|neither|nor)\b", re.I)
PLANNING = re.compile(r"\b(canonical|clip|continuity|scene_continuity|authorized|prior|boundary|establishing|tool|director|purpose|"
                      r"audience|beat|dialogue|tail|silent|silence|silently|reestablishment)\b", re.I)
SPEECH_VERB = re.compile(r"\b(speak\w*|say\w*|said|ask\w*|answer\w*|repl\w+|question\w*|affirm\w*|press\w+|tell\w*|talk\w*|call\w*|"
                         r"shout\w*|whisper\w*|exclaim\w*|explain\w*|describ\w*|promis\w*|confirm\w*|respond\w*|greet\w*|laugh\w*|"
                         r"voice\w*|word\w*|line|lines|conversation|chat\w*|mention\w*|recount\w*|shar(?:e|es|ing))\b", re.I)
CUT_REQUEST = re.compile(r"\bcuts? to\b", re.I)
DELIVERY = {"FAST_URGENT": "quickly and urgently", "SLOW_DELIBERATE": "slowly and deliberately"}
POSITIVE_REWRITES = [
    (re.compile(r",?\s*without (articulating|speaking|vocalizing)", re.I), ""),
    (re.compile(r"\bglide silently\b", re.I), "glide"),
    (re.compile(r"\bcompletely silent\b", re.I), "quiet"),
]


def spoken_seconds(turns) -> float:
    words = sum(len(re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", t["text"])) for t in turns)
    return words * SEC_PER_WORD + BREATH * max(0, len(turns) - 1)


def legal_frames(frames: float) -> int:
    """Smallest 17k+5 frame count >= frames."""
    k = math.ceil((math.ceil(frames - 1e-9) - 5) / 17)
    return 17 * max(k, 0) + 5


def plan_frames(turns, mode: str, planned_frames: int) -> dict:
    if not turns:
        return {"frames": legal_frames(planned_frames), "split_required": False, "content_seconds": None}
    seconds = HEAD + spoken_seconds(turns) + TAIL
    context = CONTINUE_CONTEXT_FRAMES if mode == "CONTINUE" else 0     # the context head is trimmed from the delivered clip
    need = legal_frames(seconds * FPS + context)
    return {"frames": min(max(need, MIN_FRAMES), MAX_FRAMES), "split_required": need > MAX_FRAMES, "content_seconds": round(seconds, 3)}


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|;\s*", text or "") if s.strip(" .;")]


def _period(s: str) -> str:
    s = s.strip().rstrip(";,")
    s = re.sub(r"^(Ambience|Ambient|Audio|SFX)\s*:\s*", "", s)
    s = s[:1].upper() + s[1:]
    return s if s.endswith((".", "!", "?")) else s + "."


def _clean(text: str, field: str, log: list, *, drop_planning=False, drop_speech=False, absent=()) -> list[str]:
    out = []
    for sentence in _sentences(text):
        original = sentence
        for pattern, repl in POSITIVE_REWRITES:
            sentence = pattern.sub(repl, sentence)
        if drop_speech and SPEECH_VERB.search(sentence):
            # keep the physical part in front of the speech clause ("turns his head and speaks" -> "turns his head")
            head = re.split(r",?\s+(?:and|as|while|then)\s+(?=\S*\s*(?:" + SPEECH_VERB.pattern + "))", sentence, maxsplit=1, flags=re.I)[0]
            head = re.sub(r"\s+(?:and|then)\s*$", "", head)
            sentence = "" if SPEECH_VERB.search(head) else head
        reason = None
        if not sentence.strip(" ."):
            reason = "speech clause"
        elif NEGATION.search(sentence):
            reason = "negation"
        elif drop_planning and PLANNING.search(sentence):
            reason = "planning prose"
        elif any(re.search(rf"\b{re.escape(n)}\b", sentence, re.I) for n in absent):
            reason = "mentions an absent character"
        if reason:
            log.append({"field": field, "dropped": original, "reason": reason})
            continue
        if sentence != original:
            log.append({"field": field, "rewritten": original, "to": sentence})
        out.append(_period(sentence))
    return out


def _camera(spec: dict, log: list) -> str:
    text = " ".join(filter(None, [spec.get("camera") or "", ((spec.get("shot_intent") or {}).get("camera_movement") or "")])).lower()
    moves = [(m.start(), phrase) for pattern, phrase in (
        (r"push[- ]?in|dolly[- ]?in", "pushes in with small amplitude at slow speed"),
        (r"pull[- ]?(?:out|back)|dolly[- ]?out", "pulls out with small amplitude at slow speed"),
        (r"pan(?:s|ning)? left", "pans left at slow speed"),
        (r"pan(?:s|ning)? right", "pans right at slow speed"),
        (r"lateral pan|slow pan", "pans at slow speed"),
        (r"tracking", "follows in a tracking shot at slow speed"),
        (r"tilt(?:s|ing)? up", "tilts up at slow speed"),
        (r"tilt(?:s|ing)? down", "tilts down at slow speed"),
    ) for m in [re.search(pattern, text)] if m]
    if not moves:
        return "The camera holds a static shot."
    return "The camera " + ", then ".join(p for _, p in sorted(moves)) + "."


def _shot_size(spec: dict, count: int) -> str:
    text = (spec.get("camera") or "").lower()
    for key, phrase in (("two-shot", "A medium two-shot"), ("close-up", "A close-up"), ("closeup", "A close-up"),
                        ("wide", "A wide shot"), ("medium", "A medium shot")):
        if key in text:
            return phrase
    return {0: "A wide shot", 1: "A medium shot"}.get(count, "A medium two-shot")


def _is_empty_scene(spec: dict) -> bool:
    return bool(re.search(r"no characters? (?:are |is )?(?:visible|present|in)", " ".join(
        str(spec.get(k) or "") for k in ("ending_state", "actions", "continuity")), re.I)) and not spec.get("dialogue_turns")


def compile_clip(spec: dict, roster: list[Character], mode: str = "START", planned_frames: int = 124) -> dict:
    log: list = []
    turns = sorted(spec.get("dialogue_turns") or [], key=lambda t: t.get("order", 0))
    empty = _is_empty_scene(spec)
    present_keys = [] if empty else list(spec.get("present_subject_keys") or [b["speaker_key"] for b in spec.get("bindings") or []])
    present = [(k, c) for k, c in enumerate(roster, 1) if c.key in present_keys]
    index = {c.key: k for k, c in enumerate(roster, 1)}
    for turn in turns:
        if turn["speaker_key"] not in [c.key for _, c in present]:
            raise ValueError(f"speaker {turn['speaker_key']} is not a present roster character")
    # audio k must stay <Audio k>: attach voices 1..highest speaking index (ComfyUI numbers connected audios in order)
    top = max((index[t["speaker_key"]] for t in turns), default=0)
    audios = [(k, c) for k, c in enumerate(roster[:top], 1)]
    if any(not c.has_voice for _, c in audios):
        raise ValueError("voice reference missing for a character at or below the highest speaking index")
    absent = [c.name for c in roster if c not in [p for _, p in present]]

    def label(text: str) -> str:
        for k, c in present:
            text = re.sub(rf"\b{c.name}\b", f"<Subject {k}>", text, flags=re.I)
        return text

    picture = {c.key: j for j, (_, c) in enumerate(present, 1)}
    speakers = {t["speaker_key"] for t in turns}

    definitions = [f"<Subject {k}> is {c.name}, {c.appearance}, whose appearance comes from <Picture {picture[c.key]}>." for k, c in present]
    for k, c in audios:
        definitions.append(f"<Audio {k}> is the voice-timbre reference for <Subject {k}> (S{k})." if any(k == pk for pk, _ in present)
                           else f"<Audio {k}> is the voice-timbre reference for {c.name} (S{k}).")

    retention = [f"<Subject {k}> (appears in [Shot 1]): fully_preserved - the identity, face, hair and clothing from <Picture {picture[c.key]}> are retained."
                 for k, c in present]
    for k, c in audios:
        retention.append(f"<Audio {k}>: reference - its voice timbre guides the new dialogue of {'<Subject %d>' % k if c.key in speakers else c.name}, "
                         "using the timbre alone with newly written words.")

    # ---- style and setting ---------------------------------------------------------------------------------------
    env = ((spec.get("planned_ending_state") or {}).get("environment_state") or {})
    style = _clean(spec.get("style"), "style", log)
    if env.get("location"):
        style.append(_period(f"The setting is {env['location']}" + (f" in {env['lighting_phase']}" if env.get("lighting_phase") else "")))
    if not env.get("location"):
        # the only place some ClipSpecs name their location is a planning sentence ("..., harbor setting."): keep the place
        found = re.search(r"\b(?:same\s+)?([a-z]+) setting\b", spec.get("continuity") or "", re.I)
        if found and found.group(1).lower() not in ("same", "the", "this"):
            style.append(f"The setting is a {found.group(1).lower()}.")
            log.append({"field": "continuity", "kept_location": found.group(1)})
        elif not re.search(r"environment is", spec.get("continuity") or "", re.I):
            log.append({"field": "setting", "warning": "ClipSpec names no location; the model is free to invent the background"})
    setting = _clean(spec.get("continuity"), "continuity", log, drop_planning=True, drop_speech=True, absent=absent)

    # ---- shot narrative ------------------------------------------------------------------------------------------
    shot = [_period(f"{_shot_size(spec, len(present))} frames " + (" and ".join(f"<Subject {k}>" for k, _ in present) if present else "the empty location"))]
    ordered = sorted(present, key=lambda p: {"left": 0, "center": 1, "right": 2}.get(p[1].screen_side, 1))
    if len(ordered) > 1:
        shot.append(_period(", and ".join(f"<Subject {k}> stands on the {c.screen_side} side of the frame" for k, c in ordered)))
    elif ordered:
        shot.append(f"<Subject {ordered[0][0]}> is alone in the frame.")
    if empty:
        shot.append("Only the scenery fills the frame, and the location stays empty of people from the first frame to the last.")
    shot += [label(s) for s in setting]
    shot.append(_camera(spec, log))
    actions = _clean(spec.get("actions"), "actions", log, drop_speech=bool(turns), absent=absent)
    if empty:
        actions = [a for a in actions if not a.lower().startswith("the camera")]
    shot += [label(a) for a in actions]

    previous = None
    for turn in turns:
        k = index[turn["speaker_key"]]
        c = roster[k - 1]
        others = [pk for pk, _ in present if pk != k]
        text = turn["text"].strip()
        if text[-1:].isalnum():
            text += "."
        manner = DELIVERY.get(turn.get("delivery_intent") or "", "")
        lead = f"<Subject {k}> (S{k})" + (" turns toward " + f"<Subject {others[0]}>" if others and previous is None else "")
        verb = " and says" if " turns toward " in lead else (" replies" if previous not in (None, k) else " says")
        shot.append(f"{lead}{verb}{' ' + manner if manner else ''} in the voice timbre of <Audio {k}>, "
                    f"<d>[{turn.get('language') or 'English'}] {text}</d>")
        closing = f"<Subject {k}> closes {c.possessive} lips"
        closing += f" and keeps {c.possessive} eyes on <Subject {others[0]}>." if others else f" and holds a calm, quiet expression."
        shot.append(closing)
        if others:
            listeners = " and ".join(f"<Subject {o}>" for o in others)
            shot.append(f"{listeners} listens with lips gently closed and a small attentive reaction in the eyes and brows.")
        previous = k
    if not turns and present:
        who = " and ".join(f"<Subject {k}>" for k, _ in present)
        shot.append(f"{who} {'keep their' if len(present) > 1 else 'keeps ' + present[0][1].possessive} lips gently closed and "
                    "expresses everything through eyes, posture and movement.")

    ending = _clean(spec.get("ending_state"), "ending_state", log, drop_speech=bool(turns), absent=absent)
    ending = [label(re.sub(r"\bThe golden light persists\.", "The golden light rests on the scene.", e)) for e in ending]
    if empty:
        ending.append("The final frame shows only the location itself: scenery, water, sky and light.")
    elif turns or present:
        ending.append("The shot ends on " + " and ".join(f"<Subject {k}>" for k, _ in present) + " at rest with mouths closed.")
    shot += ending

    narrative = "[Shot 1] " + " ".join(shot)
    cut = CUT_REQUEST.search(f"{spec.get('camera') or ''} {spec.get('actions') or ''}")
    if cut:
        log.append({"field": "camera/actions", "warning": "ClipSpec asks for a cut; add [Shot 2] At MM:SS.mmm by hand (not auto-compiled)"})

    soundscape = _clean(spec.get("audio"), "audio", log, drop_planning=True, drop_speech=True)
    if not soundscape:
        soundscape = ["Soft ambient sound of the location continues throughout."]
        log.append({"field": "audio", "warning": "no usable ambience in spec.audio; generic ambience used"})

    task = "[reference generation + audio reference]" if audios else "[reference generation]"
    subjects = " and ".join(f"<Subject {k}>" for k, _ in present) or "the empty location"
    summary = f"{task} The target video is one continuous shot of {subjects}."
    if turns:
        used = " and ".join(f"<Audio {index[key]}>" for key in sorted(speakers, key=index.get))
        summary += f" It uses {used} as voice-timbre reference for the spoken English dialogue."

    prompt = "\n".join([
        "subject_definitions:", *(definitions or ["N/A"]), "",
        "summary:", summary, "",
        "retention_analysis:", *(retention or ["N/A"]), "",
        "detailed_description:", " ".join(style), narrative, "",
        "overall_soundscape:", " ".join(soundscape), "",
        "non_diegetic_music:", "N/A",
    ])
    frames = plan_frames(turns, mode, planned_frames)
    return {
        "compiler_version": COMPILER_VERSION, "prompt": prompt, "mode": mode, **frames,
        "clip_duration_value": round(frames["frames"] / FPS, 4),
        "output_frames": frames["frames"] - (CONTINUE_CONTEXT_FRAMES if mode == "CONTINUE" else 0),
        "ref_images": [c.key for _, c in present], "ref_audios": [c.key for _, c in audios],
        "empty_scene": empty, "description_words": len(" ".join(style + [narrative]).split()), "log": log,
    }
