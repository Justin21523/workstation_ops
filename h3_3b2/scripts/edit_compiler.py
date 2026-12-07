import pathlib
def sub(path, old, new, count=1):
    p = pathlib.Path(path); s = p.read_text(); assert s.count(old) >= 1, (path, old[:60]); p.write_text(s.replace(old, new, count))
C = "planning/h3_prompt_v3/compiler.py"
sub(C, 'COMPILER_VERSION = "r5-v3.1"\n', '''COMPILER_VERSION = "r5-v3.2"
LEGACY_VERSION = "r5-v3.1"
VERSIONS = (LEGACY_VERSION, COMPILER_VERSION)
MAX_REF_IMAGES = 9      # official MiniMaxH3ReferenceToVideo node: ref_images max=9, ref_audios max=3
EVENT_SEC = 1.0
VOCAL_EVENTS = {
    "laugh": (r"laugh|chuckl|giggl", "lets out a short, warm, wordless laugh"),
    "gasp": (r"gasp", "draws a quick, surprised gasp"),
    "sigh": (r"sigh", "breathes out a soft, long sigh"),
    "exclaim": (r"exclaim|exclamation|cheer|yelp", "gives a bright, wordless exclamation of surprise"),
}
''')
sub(C, '''def timestamp(seconds: float) -> str:''', '''def parse_vocal_events(events: list[str], characters: list[dict], present: list[str]) -> list[dict]:
    """Free-text events -> {speaker_key, kind, after, text}. Anything unsupported or ownerless is an error, never dropped."""
    out = []
    for text in events or []:
        kinds = [k for k, (pattern, _) in VOCAL_EVENTS.items() if re.search(pattern, text, re.I)]
        if len(kinds) != 1:
            raise V31Error("VOCAL_EVENT_UNSUPPORTED", f"{text!r}: supported kinds are {sorted(VOCAL_EVENTS)}, one per event")
        owners = [c["speaker_key"] for c in characters
                  if re.search(rf"\\b({re.escape(c['name'])}|{re.escape(c['speaker_key'])})\\b", text, re.I)]
        if not owners and len(present) == 1:
            owners = list(present)
        if len(owners) != 1 or owners[0] not in present:
            raise V31Error("VOCAL_EVENT_OWNER_MISSING", f"{text!r}: name exactly one present character")
        out.append({"speaker_key": owners[0], "kind": kinds[0], "after": bool(re.search(r"\\bafter\\b", text, re.I)), "text": text})
    return out


def timestamp(seconds: float) -> str:''')
sub(C, '''def plan_frames(turns: list[dict], mode: str, planned_frames: int, context_frames: int) -> dict[str, Any]:
    context = context_frames if mode == "CONTINUE" else 0
    if not turns:''', '''def plan_frames(turns: list[dict], mode: str, planned_frames: int, context_frames: int, events: int = 0) -> dict[str, Any]:
    context = context_frames if mode == "CONTINUE" else 0
    if not turns and not events:''')
sub(C, '''    seconds = HEAD + sum(word_count(t["text"]) * SEC_PER_WORD for t in turns) + BREATH * (len(turns) - 1) + TAIL
''', '''    seconds = (HEAD + sum(word_count(t["text"]) * SEC_PER_WORD for t in turns) + BREATH * max(len(turns) - 1, 0) + TAIL
               + EVENT_SEC * events)
''')
sub(C, '''    settings = inputs.get("settings") or {}
    mode = inputs["mode"]''', '''    settings = inputs.get("settings") or {}
    version = inputs.get("compiler") or LEGACY_VERSION
    modern = version == COMPILER_VERSION
    mode = inputs["mode"]''')
sub(C, '''    speakers = list(dict.fromkeys(t["speaker_key"] for t in turns))
    if any(k not in present_keys for k in speakers):''', '''    speakers = list(dict.fromkeys(t["speaker_key"] for t in turns))
    events = parse_vocal_events(list(spec.get("intentional_vocal_events") or []), inputs["characters"], present_keys) if modern else []
    speakers += [e["speaker_key"] for e in events if e["speaker_key"] not in speakers]
    speakers = list(dict.fromkeys(speakers))
    if modern and len(present_keys) > MAX_REF_IMAGES:
        raise V31Error("TOO_MANY_PICTURE_REFERENCES", f"the H3 node accepts at most {MAX_REF_IMAGES} reference images")
    if any(k not in present_keys for k in speakers):''')
sub(C, '''    blocking_source''', '''    blocking_source''')
sub(C, '''    frames = plan_frames(turns, mode, inputs.get("planned_frames") or 124, inputs.get("context_frames") or 22)
    split_reasons = []''', '''    frames = plan_frames(turns, mode, inputs.get("planned_frames") or 124, inputs.get("context_frames") or 22, len(events))
    split_reasons = []
    turn_split = modern and len(speakers) > 1 and not settings.get("allow_multi_voice")
    if turn_split:
        split_reasons.append(f"turn_split: {len(speakers)} vocal characters, one voice per clip")''')
sub(C, '''        split_reasons.append("dialogue is longer than 141 frames")''', '''        split_reasons.append("duration_split: dialogue is longer than 141 frames" if modern else "dialogue is longer than 141 frames")''')
sub(C, '''    def line(turn: dict, previous: str | None) -> list[str]:''', '''    def vocal(event: dict) -> list[str]:
        key = event["speaker_key"]
        others = [k for k in subject_order if k != key]
        out = [f"{tag(key)} (S{sx[key]}), {registry[key]['marker']}, {VOCAL_EVENTS[event['kind']][1]} in the voice timbre of <Audio {audio[key]}>."]
        if others:
            out.append(f"{' and '.join(tag(o) for o in others)} watches with lips gently closed and a warm reaction in the eyes.")
        return out

    def line(turn: dict, previous: str | None) -> list[str]:''')
sub(C, '''    else:
        for turn in turns:
            shots[0] += line(turn, previous)
            previous = turn["speaker_key"]
    if not turns and subject_order:''', '''    else:
        for event in (e for e in events if not e["after"]):
            shots[0] += vocal(event)
        for turn in turns:
            shots[0] += line(turn, previous)
            previous = turn["speaker_key"]
    for event in (e for e in events if e["after"] or (resolved_plan == "cut" and len(groups) > 1)):
        shots[-1] += vocal(event)
    if not turns and not events and subject_order:''')
sub(C, '''    task = "[reference generation + audio reference]"''', '''    task = "[reference generation + audio reference]"''')
sub(C, '''        "compiler_version": COMPILER_VERSION,''', '''        "compiler_version": version,
        "turn_split": turn_split,
        "vocal_events": [{**e, "phrase": VOCAL_EVENTS[e["kind"]][1]} for e in events],''')
V = "planning/h3_prompt_v3/coverage.py"
sub(V, '''    if not turns and ("<d>" in prompt or "<Audio" in prompt):''', '''    events = compiled.get("vocal_events") or []
    for event in events:
        b = bound.get(event["speaker_key"])
        if not b or not b["audio"] or event["phrase"] not in detailed:
            bad.append("INTENTIONAL_VOCAL_EVENTS")
    if len(events) != len(spec.get("intentional_vocal_events") or []) and compiled["compiler_version"] == "r5-v3.2":
        bad.append("INTENTIONAL_VOCAL_EVENTS")
    if not turns and ("<d>" in prompt or (not events and "<Audio" in prompt)):''')
K = "production/contract.py"
sub(K, 'if recompile_prompt_profile == _H3_PROMPT_V31:', 'if recompile_prompt_profile in _H3_PROMPT_V3X:')
sub(K, '_H3_PROMPT_V31 = "r5-v3.1"\n', '_H3_PROMPT_V31 = "r5-v3.1"\n_H3_PROMPT_V3X = ("r5-v3.1", "r5-v3.2")\n')
sub(K, 'if str(quality.get("prompt_profile") or "") != _H3_PROMPT_V31:', 'if str(quality.get("prompt_profile") or "") not in _H3_PROMPT_V3X:')
sub(K, '"compiler_profile": _H3_PROMPT_V31,', '"compiler_profile": compiled["compiler_version"],')
sub(K, '{"violations": violations, "prompt_profile": _H3_PROMPT_V31}', '{"violations": violations, "prompt_profile": compiled["compiler_version"]}')
