import pathlib
def sub(path, old, new, count=1):
    p = pathlib.Path(path); s = p.read_text(); assert old in s, (path, old[:70]); p.write_text(s.replace(old, new, count))
S = "src/h3_studio/"
E = S + "production/episode_assembly.py"
sub(E, "from h3_studio.db.models import AssemblyRun, Clip, Episode\n",
       "from h3_studio.db.models import AssemblyRun, CandidateSpeechWindow, Clip, Episode, EpisodePromptSetting\n")
sub(E, "        media.append(media_item)\n", '''        setting = session.get(EpisodePromptSetting, episode.id)
        if setting is not None and setting.prompt_compiler == "v3":
            window = session.get(CandidateSpeechWindow, candidate.id)
            if window is not None:
                duration = float(media_item["duration_sec"])
                start = max(window.speech_in - settings.assembly_speech_pre_sec, 0.0)
                end = min(window.speech_out + settings.assembly_speech_post_sec, duration)
                media_item["trim"] = {"start_sec": round(start, 3), "end_sec": round(end, 3),
                                      "removed_head_sec": round(start, 3), "removed_tail_sec": round(duration - end, 3)}
            elif (candidate.clip_spec_json or {}).get("dialogue_turns"):
                warnings.append(f"clip {clip.clip_index} has no measured speech window; used untrimmed")
        media.append(media_item)
''')
sub(E, '''                    "ffmpeg", "-y", "-hide_banner", "-i", str(Path(item["path"])),
                    "-map", "0:v:0", "-map", "0:a:0",''', '''                    "ffmpeg", "-y", "-hide_banner", "-i", str(Path(item["path"])),
                    # trims only this export copy; canonical video and latent stay untouched
                    *(["-ss", str(item["trim"]["start_sec"]), "-to", str(item["trim"]["end_sec"])] if item.get("trim") else []),
                    "-map", "0:v:0", "-map", "0:a:0",''')
sub(S + "core/config.py", '    ffprobe_path: Path = Path("/usr/bin/ffprobe")\n', '''    ffprobe_path: Path = Path("/usr/bin/ffprobe")
    # padding kept around the measured speech when assembly trims a speaking-turn Clip
    assembly_speech_pre_sec: float = Field(default=0.15, ge=0, le=2)
    assembly_speech_post_sec: float = Field(default=0.35, ge=0, le=2)
''')
P = S + "story/packet.py"
sub(P, '''    try:
        accepted_runtime = pacing.get("accepted_effective_runtime_sec", 0.0)''', '''    if packet_session is not None:
        from h3_studio.planning.h3_prompt_v3.expansion import planned_runtime

        turns_runtime = planned_runtime(packet_session, episode.id)
        if turns_runtime["turn_clips"]:  # real frame counts of expanded speaking-turn Clips (absent when unused)
            pacing["planned_turn_runtime_sec"] = turns_runtime["pending_seconds"]
    try:
        accepted_runtime = pacing.get("accepted_effective_runtime_sec", 0.0)''')
T = "tests/test_health.py"
sub(T, "g6h7i8j9k0l1", "h7i8j9k0l1m2")
