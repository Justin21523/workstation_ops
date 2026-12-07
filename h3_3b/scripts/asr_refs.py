import os, sys
os.environ["CUDA_VISIBLE_DEVICES"] = ""
os.nice(10)
from faster_whisper import WhisperModel
m = WhisperModel("/mnt/c/ai_tools/asr_probe/models/faster-whisper-large-v3", device="cpu", compute_type="int8", cpu_threads=8)
for path in sys.argv[1:]:
    print("==", os.path.basename(path))
    import subprocess, numpy as np
    raw = subprocess.run(["ffmpeg","-v","error","-i",path,"-ac","1","-ar","16000","-f","s16le","-"],capture_output=True,check=True).stdout
    segs, info = m.transcribe(np.frombuffer(raw,np.int16).astype(np.float32)/32768, language="en", beam_size=5, word_timestamps=True)
    for s in segs:
        print(f"[{s.start:6.2f}-{s.end:6.2f}] {s.text}")
        print("    " + " ".join(f"{w.word.strip()}({w.start:.2f}-{w.end:.2f})" for w in s.words))
