"""H3-0 B2: CPU ASR (faster-whisper large-v3 int8, cpu_threads=8, never the GPU) + CER / speech rate vs the script dialogue.
usage: asr_eval.py <samples.json> <out.json>     samples = [{label, video, script (str), duration_hint?}]"""
import json, os, re, subprocess, sys, tempfile, time, wave
import numpy as np
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")           # keep it off the 5080
import jiwer
from faster_whisper import WhisperModel

MODEL = "/mnt/c/ai_tools/asr_probe/models/faster-whisper-large-v3"
OUTDIR = "/mnt/c/ai_tools/comfyui/output"


def norm(t):
    t = t.lower().replace("’", "'")
    t = re.sub(r"[^a-z0-9'\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def extract(video, wav):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], check=True)


def main():
    samples = json.load(open(sys.argv[1]))
    model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=8)
    res = []
    for s in samples:
        path = s["video"] if os.path.isabs(s["video"]) else f"{OUTDIR}/{s['video']}"
        with tempfile.TemporaryDirectory(prefix="h3_0_asr_") as d:
            wav = f"{d}/a.wav"; extract(path, wav)
            t0 = time.time()
            with wave.open(wav) as wf:
                audio = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            segs, info = model.transcribe(audio, language="en", beam_size=5, word_timestamps=True, condition_on_previous_text=False, vad_filter=False)
            segs = list(segs); took = time.time() - t0
        words = [w for sg in segs for w in (sg.words or [])]
        text = " ".join(sg.text.strip() for sg in segs).strip()
        ref, hyp = norm(s["script"]), norm(text)
        cer = jiwer.cer(ref, hyp) if ref else None
        wer = jiwer.wer(ref, hyp) if ref else None
        ref_ns, hyp_ns = ref.replace(" ", ""), hyp.replace(" ", "")
        cer_ns = jiwer.cer(ref_ns, hyp_ns) if ref_ns else None
        span = (words[-1].end - words[0].start) if len(words) >= 2 else None
        res.append({"label": s["label"], "video": path, "audio_duration_s": round(info.duration, 2), "script": s["script"], "asr": text,
                    "cer": round(cer, 3) if cer is not None else None, "cer_no_space": round(cer_ns, 3) if cer_ns is not None else None, "wer": round(wer, 3) if wer is not None else None,
                    "script_chars": len(ref_ns), "asr_chars": len(hyp_ns), "extra_chars": max(0, len(hyp_ns) - len(ref_ns)),
                    "speech_span_s": round(span, 2) if span else None,
                    "asr_chars_per_s": round(len(hyp_ns) / span, 2) if span else None, "script_chars_per_s_over_clip": round(len(ref_ns) / info.duration, 2),
                    "words": [{"w": w.word.strip(), "s": round(w.start, 2), "e": round(w.end, 2), "p": round(w.probability, 2)} for w in words], "asr_seconds": round(took, 1)})
        print(f"{s['label']}: CER {res[-1]['cer']} | ref: {s['script']!r} | asr: {text!r}", flush=True)
    json.dump(res, open(sys.argv[2], "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
