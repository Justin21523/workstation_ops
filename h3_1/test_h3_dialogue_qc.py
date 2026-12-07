"""H3-1 unit test: run h3-dialogue-qc on the 11 H3-0 sample candidates; real clips must be PASS, EP7 controls FAIL (H3-0 result)."""
import json, subprocess, sys
S = [s for s in json.load(open("/mnt/c/ai_projects/workstation_ops/h3_0/evidence/samples.json")) if s["group"] != "reference"]
assert len(S) == 11, len(S)
bad, rows = 0, []
for s in S:
    exp = "FAIL" if s["label"].startswith("EP7") else "PASS"
    out = json.loads(subprocess.run(["h3-dialogue-qc", s["id"], "--json"], capture_output=True, text=True, check=True).stdout)[0]
    ok = out["verdict"] == exp
    bad += not ok
    rows.append({"label": s["label"], "expected": exp, "verdict": out["verdict"], "cer": out["cer"], "extra_chars": out["extra_chars"], "ok": ok})
    print(("OK  " if ok else "BAD ") + f"{s['label']:26} expect {exp} got {out['verdict']} CER {out['cer']} extra {out['extra_chars']}", flush=True)
json.dump(rows, open("/mnt/c/ai_projects/workstation_ops/h3_1/evidence/qc_unit_test.json", "w"), indent=1)
print("RESULT", "PASS" if not bad else f"FAIL ({bad})")
sys.exit(1 if bad else 0)
