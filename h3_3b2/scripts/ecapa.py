"""Shared ECAPA embedding (CPU only) and audio helpers."""
import os
os.environ["CUDA_VISIBLE_DEVICES"] = ""
import subprocess
import numpy as np, torch
from speechbrain.lobes.features import Fbank
from speechbrain.lobes.models.ECAPA_TDNN import ECAPA_TDNN
from speechbrain.processing.features import InputNormalization
torch.set_num_threads(8)
SR = 16000
CK = "/mnt/c/ai_models/audio/tts/speechbrain/ecapa-voxceleb/local/embedding_model.ckpt"
feat, norm = Fbank(n_mels=80), InputNormalization(norm_type="sentence", std_norm=False)
net = ECAPA_TDNN(input_size=80, channels=[1024, 1024, 1024, 1024, 3072], kernel_sizes=[5, 3, 3, 3, 1], dilations=[1, 2, 3, 4, 1], attention_channels=128, lin_neurons=192)
net.load_state_dict(torch.load(CK, map_location="cpu", weights_only=True)); net.eval()


def load(path, start=None, end=None):
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"]
    a = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.int16).astype(np.float32) / 32768.0
    return a[int((start or 0) * SR): int(end * SR) if end is not None else None].copy()


def emb(a):
    x = torch.from_numpy(np.ascontiguousarray(a))[None]
    with torch.no_grad():
        lens = torch.ones(1)
        e = net(norm(feat(x), lens), lens)[0, 0]
    return (e / e.norm()).numpy()


def unit(v):
    return v / np.linalg.norm(v)


def frame_db(a, win=0.02):
    n = int(win * SR)
    f = a[: len(a) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((f ** 2).mean(1)) + 1e-9)


def speech_mask(a):
    db = frame_db(a)
    return db > max(-45.0, np.percentile(db, 95) - 30)


def f0_semitones(a):
    """Autocorrelation pitch of voiced 40 ms frames; returns (median Hz, std in semitones)."""
    n, hop, out = int(0.04 * SR), int(0.01 * SR), []
    for i in range(0, len(a) - n, hop):
        x = a[i:i + n] - a[i:i + n].mean()
        if np.sqrt((x ** 2).mean()) < 0.01:
            continue
        r = np.correlate(x, x, "full")[n - 1:]
        lo, hi = SR // 600, SR // 80
        k = lo + int(np.argmax(r[lo:hi]))
        if r[k] / r[0] > 0.5:
            out.append(SR / k)
    if len(out) < 10:
        return None, None
    med = float(np.median(out))
    st = 12 * np.log2(np.array(out) / med)
    st = st[np.abs(st) < 12]  # drop octave errors
    return round(med, 1), round(float(st.std()), 2)
