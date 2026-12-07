import json, sys
sys.path.insert(0, "/mnt/c/ai_tools/voice_intake")
import numpy as np, vi_audio as au
from faster_whisper.vad import VadOptions, get_speech_timestamps
W = "/mnt/c/ai_projects/workstation_ops/h3_3b4"
for name, key in (("cmp", "D1_97001_X2"), ("b3", "D2_96001")):
    v = json.load(open(f"{W}/evidence/joins_{name}.json"))[key]
    a = au.load(v["file"]); n = au.SR // 20
    at = v["joins"][0]["at"]
    spans = [(round(t["start"] / au.SR, 2), round(t["end"] / au.SR, 2)) for t in get_speech_timestamps(a, VadOptions(min_silence_duration_ms=40, speech_pad_ms=0))]
    print(key, "join at", at, "vad", spans[:6])
    for k in range(int((at - 0.5) * 20), int((at + 0.5) * 20)):
        part = a[k * n:(k + 1) * n]
        print(f"{k / 20:.2f}:{20 * np.log10(np.sqrt((part ** 2).mean()) + 1e-6):.0f}", end="  ")
    print()
