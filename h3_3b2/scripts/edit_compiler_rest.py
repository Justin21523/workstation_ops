import pathlib
def sub(path, old, new, count=1):
    p = pathlib.Path(path); s = p.read_text(); assert s.count(old) >= 1, (path, old[:60]); p.write_text(s.replace(old, new, count))
C = "planning/h3_prompt_v3/compiler.py"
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
