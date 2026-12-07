#!/bin/bash
# C3: 10 real questions through `hermes -z` (default profile, local platform, MCP server "rag"); outputs per question + audit time window
D=/mnt/c/ai_projects/workstation_ops/m14/m14_5/evidence/C3
python3 - <<'PY'
import json,subprocess,time,os
D="/mnt/c/ai_projects/workstation_ops/m14/m14_5/evidence/C3"
for q in json.load(open("/mnt/c/ai_projects/workstation_ops/m14/m14_5/scripts/c3_questions.json")):
    t0=time.time()
    r=subprocess.run(["hermes","-z",q["q"]],capture_output=True,text=True,timeout=900)
    json.dump({"n":q["n"],"q":q["q"],"t_start":t0,"t_end":time.time(),"rc":r.returncode,"answer":r.stdout,"stderr_tail":r.stderr[-500:]},open(f"{D}/q{q['n']:02d}.json","w"),ensure_ascii=False,indent=1)
    print(q["n"],"rc",r.returncode,round(time.time()-t0,1),"s",flush=True)
PY
