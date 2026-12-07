"""C3 verification: extract every path-like citation from each answer, check it exists on disk (absolute) or resolves (relative / bare name);
check rag tool use from the rag-mcp audit log in the question's time window; check expected source cited."""
import json, re, os, glob, subprocess, sys, time, datetime
D = "/mnt/c/ai_projects/workstation_ops/m14/m14_4/evidence/C3"
Q = {q["n"]: q for q in json.load(open("/mnt/c/ai_projects/workstation_ops/m14/m14_4/scripts/c3_questions.json"))}
ROOTS = ["/mnt/c/ai_projects/workstation_ops", "/mnt/c/ai_projects", "/mnt/c/ai_tools", "/home/justin/.hermes"]
audit = []
for f in sorted(glob.glob("/mnt/c/ai_projects/agent_audit/rag_mcp_*.jsonl")):
    audit += [json.loads(l) for l in open(f)]
def ts(s): return datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z").timestamp()
ABS = re.compile(r"(/(?:mnt|home|tmp)/[^\s`'\"<>\)\]）】,，;；、。:：]+(?::[0-9\-]+)?)")
REL = re.compile(r"(?<![/\w.])([\w.\-]+(?:/[\w.\-]+)*\.(?:md|mp4|json|py|txt|wav|jpg|jpeg|png|sh|yaml|yml|sqlite|jsonl|service|timer))\b")
def clean(p): return re.sub(r":[0-9\-]+$", "", p.rstrip(".*_"))
def resolve(tok):
    if tok.startswith("/"):
        return os.path.exists(clean(tok)), clean(tok)
    for r in ROOTS:
        c = os.path.join(r, tok)
        if os.path.exists(c): return True, c
    base = os.path.basename(tok)
    hits = subprocess.run(["find", "/mnt/c/ai_projects", "/mnt/c/ai_tools/agent", "-name", base, "-not", "-path", "*/node_modules/*"], capture_output=True, text=True, timeout=60).stdout.split()
    return bool(hits), (hits[0] if hits else tok)
out = []; ok_src = 0; bad_paths = 0
for n in sorted(Q):
    p = f"{D}/q{n:02d}.json"
    if not os.path.exists(p): continue
    d = json.load(open(p)); a = d["answer"]
    abs_tokens = {clean(m) for m in ABS.findall(a)}
    rel_tokens = {m for m in REL.findall(a) if not any(m in t for t in abs_tokens)}
    cites = []
    for t in sorted(abs_tokens | rel_tokens):
        ex, where = resolve(t); cites.append({"cited": t, "exists": ex, "resolved": where})
    calls = [x for x in audit if d["t_start"] - 1 <= ts(x["ts"]) <= d["t_end"] + 1 and x["client"] != "t"]
    expect = Q[n]["expect_files"]
    src_ok = any(any(c["cited"].endswith(e) or c["resolved"].endswith(e) or os.path.basename(c["resolved"]) == os.path.basename(e) for e in expect) and c["exists"] for c in cites)
    bad = [c for c in cites if not c["exists"]]
    out.append({"n": n, "kind": Q[n]["kind"], "q": Q[n]["q"], "seconds": round(d["t_end"] - d["t_start"], 1), "rag_calls": [(c["tool"], c.get("mode"), c.get("n")) for c in calls],
                "rag_used": bool(calls), "cited": cites, "nonexistent": [c["cited"] for c in bad], "expected_source_cited": src_ok, "answer_head": a[:600]})
    ok_src += src_ok; bad_paths += len(bad)
json.dump(out, open(f"{D}/C3_verification.json", "w"), ensure_ascii=False, indent=1)
for o in out:
    print(f"Q{o['n']:02d} {o['kind']:8s} rag_used={o['rag_used']!s:5} {o['rag_calls']} src_ok={o['expected_source_cited']} paths={len(o['cited'])} nonexistent={o['nonexistent']}")
print("expected-source cited:", ok_src, "/", len(out), "  nonexistent cited paths total:", bad_paths)
