"""Compile real ClipSpecs (EP7/EP5/EP1) through project_h3_execution_prompt; writes outputs for before/after comparison.
usage: golden.py <out.json>"""
import json, sys, urllib.request
from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.schemas import ClipSpec
S = json.load(open("/mnt/c/ai_projects/workstation_ops/h3_0/evidence/samples.json"))
want = ["EP7c1#79(base,H3-path)", "EP5c1#2", "EP6c1#3", "EP1c2#4", "EP1c6#1", "EP1c10#1", "EP1c4#1"]
fmt = lambda c: f"{c[:8]}-{c[8:12]}-{c[12:16]}-{c[16:20]}-{c[20:]}"
out = {}
for s in S:
    if s["label"] not in want:
        continue
    d = json.load(urllib.request.urlopen(f"http://127.0.0.1:8000/api/v1/review/candidates/{fmt(s['id'])}/detail"))
    cs = {k: v for k, v in d["clip_spec"].items() if k not in ("proposal_sha256", "compiled_authority_hash", "compiler_version", "field_provenance")}
    spec = ClipSpec.model_validate(cs)
    ex = d["execution_snapshot"]
    tags = {b.speaker_key: f"<Audio {b.audio_slot_index}>" for b in spec.bindings}
    geo = ex.get("runtime_geometry") or {}
    kw = dict(speaker_audio_tags=tags, sampled_duration_sec=geo.get("sampled_duration_sec") or 5.17, effective_new_footage_sec=geo.get("effective_new_footage_sec") or 5.17,
              prompt_profile=(ex.get("h3_execution_prompt") or {}).get("prompt_profile") or "H3_OFFICIAL_NATIVE_REF2VA_V2")
    try:
        r = project_h3_execution_prompt(spec, **kw)
        out[s["label"]] = {"text": r.text, "stored_equal": r.text.strip() == (d["prompt"] or "").strip(), "profile": kw["prompt_profile"]}
    except Exception as e:
        out[s["label"]] = {"error": f"{type(e).__name__}: {e}"[:300]}
    print(s["label"], {k: v for k, v in out[s["label"]].items() if k != "text"})
json.dump(out, open(sys.argv[1], "w"), ensure_ascii=False, indent=1)
