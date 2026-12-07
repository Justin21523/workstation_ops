"""Where does the first scripted word start in the untrimmed audio? (cut ends at 22/24 s)"""
import json, re, sys
sys.path.insert(0, "/mnt/c/ai_tools/voice_intake")
import vi_audio as au
W = "/mnt/c/ai_projects/workstation_ops/h3_3b3"
for name, path in json.load(open(W + "/evidence/cmp_ctx.json.out")).items():
    a = au.load(path)
    vad = au.vad(a)
    words = [(w["word"].strip(), round(w["start"], 2), round(w["end"], 2)) for w in au.words(a)]
    print(name, "vad", [(round(x, 2), round(y, 2)) for x, y in vad][:3], "words", words[:4], flush=True)
