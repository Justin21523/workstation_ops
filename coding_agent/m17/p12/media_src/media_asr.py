#!/usr/bin/env python3
"""media_asr.py WAV OUT.json -- CPU faster-whisper large-v3 (int8), run with the asr_probe venv python.  Never uses the GPU."""
import json
import os
import sys

import wave

import numpy as np
from faster_whisper import WhisperModel

MODEL = os.environ.get("MEDIA_ASR_MODEL", "/mnt/c/ai_tools/asr_probe/models/faster-whisper-large-v3")
wav, out = sys.argv[1], sys.argv[2]
m = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=int(os.environ.get("MEDIA_ASR_THREADS", "12")))
# the venv's PyAV is too old for faster-whisper's own file decoder (metadata_errors kwarg), so feed it a 16 kHz mono float32 array
with wave.open(wav) as w:
    assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getsampwidth() == 2
    audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
segs, info = m.transcribe(audio, vad_filter=True, beam_size=5, condition_on_previous_text=False)
data = {"language": info.language, "language_probability": round(info.language_probability, 3), "duration": round(info.duration, 2),
        "model": "faster-whisper-large-v3", "device": "cpu/int8",
        "segments": [{"start": s.start, "end": s.end, "text": s.text.strip()} for s in segs]}
json.dump(data, open(out, "w"), ensure_ascii=False, indent=1)
print(f"asr ok: {len(data['segments'])} segments, lang={info.language}")
