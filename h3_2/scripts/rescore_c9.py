"""C9 was scored against the EP7 line by mistake (lab bug: expected hard-coded). Rescore its stored videos against 'It was huge!'
and append corrected records (type=render, cond=C9, rescored=true); the wrong ones are marked void so summarize.py ignores them."""
import json, subprocess
P = "/mnt/c/ai_projects/workstation_ops/h3_2/evidence/results.jsonl"
rows = [json.loads(l) for l in open(P) if l.strip()]
out, new = [], []
for r in rows:
    if r.get("type") == "render" and r.get("cond") == "C9" and not r.get("rescored") and not r.get("void"):
        r["void"] = True; r["void_reason"] = "scored against wrong expected line"
        p = subprocess.run(["/home/justin/.local/bin/h3-dialogue-qc", "--file", "/mnt/c/ai_tools/comfyui/output/" + r["video"], "--expected", "It was huge!", "--json"], capture_output=True, text=True)
        j = json.loads(p.stdout)
        n = {k: v for k, v in r.items() if k not in ("void", "void_reason")}
        n.update(expected="It was huge!", rescored=True, verdict=j["verdict"], cer=j["cer"], extra_chars=j["extra_chars"], asr=j["asr"])
        new.append(n)
    out.append(r)
open(P, "w").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out + new))
print(len(new), "rescored"); [print(n["verdict"], n["cer"], n["extra_chars"], repr(n["asr"][:60])) for n in new]
