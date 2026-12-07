import pathlib


def sub(path, old, new, count=1):
    p = pathlib.Path(path); s = p.read_text()
    assert s.count(old) == count, (path, old, s.count(old))
    p.write_text(s.replace(old, new))


c = "src/h3_studio/planning/h3_prompt_v3/compiler.py"
sub(c, 'COMPILER_VERSION = "r5-v3.2"\nLEGACY_VERSION = "r5-v3.1"\nVERSIONS = (LEGACY_VERSION, COMPILER_VERSION)',
    'COMPILER_VERSION = "r5-v3.3"\nLEGACY_VERSION = "r5-v3.1"\nVERSIONS = (LEGACY_VERSION, "r5-v3.2", COMPILER_VERSION)\n'
    '# r5-v3.3: a Clip with a context head loses its first context frames, so speech starts after them plus this lead.\n'
    'CONTEXT_LEAD = 0.3')
sub(c, 'context_frames: int, events: int = 0) -> dict[str, Any]:', 'context_frames: int, events: int = 0,\n                lead: float = 0.0) -> dict[str, Any]:')
sub(c, '+ EVENT_SEC * events)\n', '+ EVENT_SEC * events + (lead if context else 0.0))\n')
sub(c, '    modern = version == COMPILER_VERSION\n', '    modern = version != LEGACY_VERSION\n    leads = version == COMPILER_VERSION and inputs["mode"] == "CONTINUE"\n')
sub(c, 'inputs.get("context_frames") or 22, len(events))\n    split_reasons', 'inputs.get("context_frames") or 22, len(events),\n                         CONTEXT_LEAD if leads else 0.0)\n    split_reasons')
sub(c, '''        for turn in turns:
            shots[0] += line(turn, previous)''', '''        if leads and turns and settings.get("lead_style") == "breath":
            first = turns[0]["speaker_key"]
            other = next((k for k in subject_order if k != first), None)
            toward = f"looks toward {tag(other)}" if other else "gazes ahead"
            shots[0].append(f"{tag(first)} first draws a soft breath and {toward} for a brief moment.")
        for turn in turns:
            shots[0] += line(turn, previous)''')
# project-level visual style: first thing in the description of every prompt, empty scenes included
sub(c, '    place = f"The setting is', '''    visual = (inputs.get("visual_style") or "").strip().rstrip(".")
    if visual:
        style = [f"The visual style is: {visual}."] + style
    place = f"The setting is''')
sub(c, '        "compiler_version": version,\n', '        "compiler_version": version,\n        "context_lead_sec": round(inputs.get("context_frames", 22) / FPS + CONTEXT_LEAD, 3) if leads else None,\n        "visual_style": visual or None,\n')

cov = "src/h3_studio/planning/h3_prompt_v3/coverage.py"
sub(cov, 'compiled["compiler_version"] == "r5-v3.2":', 'compiled["compiler_version"] != "r5-v3.1":')
sub(cov, '    if "The setting is " not in detailed:', '    if compiled.get("visual_style") and compiled["visual_style"] not in detailed:\n        bad.append("PROJECT_VISUAL_STYLE")\n    if "The setting is " not in detailed:')

t = "src/h3_studio/planning/h3_prompt_v3/turns.py"
sub(t, 'import FPS, MAX_FRAMES, V31Error,', 'import CONTEXT_LEAD, FPS, MAX_FRAMES, V31Error,')
sub(t, 'return not plan_frames(turns, "START", 124, 22, events)["over_length"]',
    '# any piece may end up behind a context head, so the lead is always reserved\n    return not plan_frames(turns, "CONTINUE", 124, 22, events, CONTEXT_LEAD)["over_length"]')
sub(t, 'frames = plan_frames(part["dialogue_turns"], "START" if role == "START" else "CONTINUE", 124, 22, len(chunk["events"]))',
    'frames = plan_frames(part["dialogue_turns"], "START" if role == "START" else "CONTINUE", 124, 22, len(chunk["events"]),\n                             CONTEXT_LEAD)')

ct = "src/h3_studio/production/contract.py"
sub(ct, '_H3_PROMPT_V3X = ("r5-v3.1", "r5-v3.2")', '_H3_PROMPT_V3X = ("r5-v3.1", "r5-v3.2", "r5-v3.3")')

a = "src/h3_studio/planning/h3_prompt_v3/apply.py"
sub(a, '    PromptCharacter,\n    PromptScene,\n', '    Project,\n    PromptCharacter,\n    PromptScene,\n')
sub(a, '"allow_multi_voice": bool(settings.get("allow_multi_voice"))},', '"allow_multi_voice": bool(settings.get("allow_multi_voice")),\n                     "lead_style": settings.get("lead_style") or "budget"},')
sub(a, '    return inputs, {c.speaker_key: c for c in characters}, voices\n', '''    project = session.get(Project, episode.project_id)
    visual = str(((project.settings_json or {}).get("visual_style") or {}).get("text") or "").strip() if project else ""
    if visual:
        inputs["visual_style"] = visual
    return inputs, {c.speaker_key: c for c in characters}, voices
''')

r = "src/h3_studio/api/routes/prompt_v3.py"
sub(r, '    auto_reroll: bool = False         # test Episodes only: the QC tool may reroll a failed Clip (max 2)\n',
    '    auto_reroll: bool = False         # test Episodes only: the QC tool may reroll a failed Clip (max 2)\n'
    '    lead_style: Literal["budget", "breath"] = "budget"   # r5-v3.3: how a context Clip waits for its context head\n')
sub(r, '''class RecompileRequest(BaseModel):''', '''class VisualStyleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str = Field(default="", max_length=600)
    source_note: str = Field(default="", max_length=200)


class RecompileRequest(BaseModel):''')
sub(r, '''            "scenes": [_row(s) for s in session.scalars(select(PromptScene).where(PromptScene.project_id == project_id))],
        }
''', '''            "scenes": [_row(s) for s in session.scalars(select(PromptScene).where(PromptScene.project_id == project_id))],
            "visual_style": ((getattr(session.get(Project, project_id), "settings_json", None) or {}).get("visual_style")),
        }


@router.put("/projects/{project_id}/prompt-registry/visual-style")
def put_visual_style(project_id: uuid.UUID, payload: VisualStyleRequest, request: Request) -> dict[str, object]:
    """Project-wide look, written into every compiled prompt. Empty text removes it."""
    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "project does not exist")
        values = dict(project.settings_json or {})
        text = payload.text.strip()
        if text:
            values["visual_style"] = {"text": text, "source_note": payload.source_note}
        else:
            values.pop("visual_style", None)
        project.settings_json = values
        session.commit()
        return {"visual_style": values.get("visual_style")}
''')

# assembly: v3 Episodes only -- per-clip loudness to one target, 40 ms crossfades, no second dynamic pass
e = "src/h3_studio/production/episode_assembly.py"
sub(e, '''                media_item["trim"] = {"start_sec": round(start, 3), "end_sec": round(end, 3),''', '''                media_item["trim"] = {"start_sec": round(start, 3), "end_sec": round(end, 3),''')
sub(e, '''        media.append(media_item)
    for previous, current in itertools.pairwise(voices):''', '''        if setting is not None and setting.prompt_compiler == "v3":
            media_item["level_clips"] = True
        media.append(media_item)
    for previous, current in itertools.pairwise(voices):''')
sub(e, '''    crf = "28" if kind == "PREVIEW" else "18"
    preset = "veryfast" if kind == "PREVIEW" else "medium"
''', '''    crf = "28" if kind == "PREVIEW" else "18"
    preset = "veryfast" if kind == "PREVIEW" else "medium"
    leveled = bool(report["media"]) and all(item.get("level_clips") for item in report["media"])
''')
sub(e, '''        result = subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-i", str(intermediate),''', '''        if leveled:
            mixed = temp_dir / "leveled.mp4"
            _level_and_crossfade(report["media"], normalized_paths, intermediate, mixed)
            intermediate = mixed
        result = subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-i", str(intermediate),''')
sub(e, '''                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:linear=true",''', '''                # leveled clips are already at the target; a second dynamic pass would move the joins again
                "-af", "alimiter=limit=0.84:level=disabled" if leveled else "loudnorm=I=-16:TP=-1.5:LRA=11:linear=true",''')
sub(e, '''def export_validation_sequence(''', '''CLIP_TARGET_LUFS = -18.0
CROSSFADE_SEC = 0.04


def _integrated_lufs(path: Path) -> float | None:
    done = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
                          capture_output=True, text=True, timeout=300, check=False)
    found = re.findall(r"I:\\s+(-?[\\d.]+) LUFS", done.stderr)
    return float(found[-1]) if found and float(found[-1]) > -69.0 else None


def _level_and_crossfade(media: list[dict[str, Any]], parts: list[Path], joined: Path, output: Path) -> None:
    """Bring each Clip to one loudness and crossfade the joins; picture and total duration are unchanged.

    Every part but the last is padded by the crossfade length, so the overlap does not shorten the sound track.
    """
    command = ["ffmpeg", "-y", "-hide_banner", "-i", str(joined)]
    chains = []
    for number, (item, part) in enumerate(zip(media, parts, strict=True), 1):
        command += ["-i", str(part)]
        loudness = _integrated_lufs(part)
        gain = 0.0 if loudness is None else max(-18.0, min(18.0, CLIP_TARGET_LUFS - loudness))
        item["leveling"] = {"input_lufs": loudness, "gain_db": round(gain, 2)}
        seconds = float(_probe(part)["format"]["duration"])
        keep = seconds + (CROSSFADE_SEC if number < len(parts) else 0.0)
        chains.append(f"[{number}:a]volume={gain:.2f}dB,apad,atrim=0:{keep:.4f},asetpts=PTS-STARTPTS[a{number}]")
    last = "a1"
    for number in range(2, len(parts) + 1):
        chains.append(f"[{last}][a{number}]acrossfade=d={CROSSFADE_SEC}:c1=tri:c2=tri[x{number}]")
        last = f"x{number}"
    command += ["-filter_complex", ";".join(chains), "-map", "0:v:0", "-map", f"[{last}]", "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", str(output)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=1800, check=False)
    if done.returncode != 0:
        raise EpisodeAssemblyError(f"FFmpeg leveling failed: {done.stderr.strip()[-500:]}")


def export_validation_sequence(''')
if "\nimport re\n" not in pathlib.Path(e).read_text():
    sub(e, "import itertools\n", "import itertools\nimport re\n")
