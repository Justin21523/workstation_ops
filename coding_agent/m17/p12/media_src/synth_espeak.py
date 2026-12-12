#!/usr/bin/env python3
"""synth_espeak.py "text" out.wav [voice]  -- offline TTS through the already-installed libespeak-ng (ctypes; no new packages).
Only used to make *synthetic* narration for the P1-3 acceptance fixtures."""
import ctypes, sys, wave
text, out = sys.argv[1], sys.argv[2]; voice = (sys.argv[3] if len(sys.argv) > 3 else "en-us").encode()
lib = ctypes.CDLL("libespeak-ng.so.1")
rate = lib.espeak_Initialize(2, 0, None, 0)         # AUDIO_OUTPUT_SYNCHRONOUS
assert rate > 0, "espeak init failed"
buf = bytearray()
CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)
def cb(wav, n, ev):
    if wav and n > 0: buf.extend(ctypes.string_at(wav, n * 2))
    return 0
c = CB(cb); lib.espeak_SetSynthCallback(c)
assert lib.espeak_SetVoiceByName(voice) == 0, "voice not found"
import os
lib.espeak_SetParameter(1, int(os.environ.get("ESPEAK_WPM", "150")), 0)                    # rate wpm
b = text.encode("utf-8"); lib.espeak_Synth(b, len(b) + 1, 0, 1, 0, 1, None, None); lib.espeak_Synchronize()
with wave.open(out, "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(bytes(buf))
print(f"wrote {out}: {len(buf)/2/rate:.1f}s @ {rate} Hz")
