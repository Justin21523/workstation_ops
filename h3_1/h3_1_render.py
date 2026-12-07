"""H3-1 step 3: N renders of one clip through the formal H3 path (reject-and-retry/reroll -> compiler -> ComfyUI), all test_run,
each scored with h3-dialogue-qc, the last one rejected at the end (never canonical).
usage: h3_1_render.py <clip_id> <n> <tag> <out.json>"""
import json, os, sqlite3, subprocess, sys, time, urllib.error, urllib.request
sys.path.insert(0, "/mnt/c/ai_tools/ops/acceptance")
import h3_test_flag
API = "http://127.0.0.1:8000/api/v1"
DB = "file:/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db?mode=ro"
REASON = "H3-1 驗證渲染（test_run），不進 canonical"
clip, n, tag, out = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
dash = lambda i: f"{i[:8]}-{i[8:12]}-{i[12:16]}-{i[16:20]}-{i[20:]}"


def latest():
    c = sqlite3.connect(DB, uri=True, timeout=10)
    try:
        r = c.execute("select ca.id, ca.candidate_number, ca.status, ca.seed, (select rj.external_job_id from render_jobs rj where rj.candidate_id=ca.id order by rj.created_at desc limit 1) "
                      "from candidates ca where ca.clip_id=? order by ca.candidate_number desc limit 1", (clip,)).fetchone()
    finally:
        c.close()
    return dict(id=r[0], number=r[1], status=r[2], seed=r[3], job=r[4])


def post(path, body=None, timeout=1200):
    req = urllib.request.Request(API + path, data=json.dumps(body or {}).encode(), method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


results = []
for i in range(n):
    h3_test_flag.arm(45, clip_ids=[clip], note=f"h3_1 {tag}")
    cur = latest()
    assert cur["status"] in ("REVIEW_PENDING", "REJECTED"), cur
    t0 = time.time()
    try:
        if cur["status"] == "REVIEW_PENDING":
            resp = post(f"/review/candidates/{dash(cur['id'])}/reject-and-retry", {"reasons": [], "reason": REASON, "retry_action": "REROLL"})
            if resp.get("auto_status") == "MANUAL_WAITING" and resp.get("clip_status") == "PROMPT_READY":
                post(f"/review/candidates/{dash(cur['id'])}/reroll")
        else:
            post(f"/review/candidates/{dash(cur['id'])}/reroll")
    except urllib.error.HTTPError as e:
        results.append({"index": i + 1, "error": f"HTTP {e.code} {e.read().decode()[:300]}"}); log(results[-1]); break
    new = None
    for _ in range(600):
        new = latest()
        if new["number"] > cur["number"]:
            break
        time.sleep(1)
    else:
        results.append({"index": i + 1, "error": "no new candidate"}); break
    log(f"#{new['number']} created seed={new['seed']} status={new['status']}")
    for _ in range(1500):                                  # wait for render + sync back to REVIEW_PENDING
        new = latest()
        if new["status"] in ("REVIEW_PENDING", "FAILED", "REJECTED", "ERROR"):
            break
        time.sleep(2)
    entry = {"index": i + 1, "candidate_number": new["number"], "candidate_id": new["id"], "seed": new["seed"], "final_status": new["status"], "seconds": round(time.time() - t0)}
    if new["status"] == "REVIEW_PENDING":
        q = subprocess.run(["h3-dialogue-qc", new["id"], "--json"], capture_output=True, text=True)
        try:
            r = json.loads(q.stdout)[0]
            entry.update(verdict=r["verdict"], cer=r["cer"], extra_chars=r["extra_chars"], speech_start_s=r["speech_start_s"], speech_end_s=r["speech_end_s"], asr=r["asr"])
        except Exception:
            entry["qc_error"] = (q.stdout + q.stderr)[-300:]
    results.append(entry)
    log(entry)
    json.dump({"tag": tag, "clip": clip, "results": results}, open(out, "w"), ensure_ascii=False, indent=1)
last = latest()
if last["status"] == "REVIEW_PENDING":                       # finish: everything ends REJECTED
    post(f"/review/candidates/{dash(last['id'])}/reject", {"reason": REASON}); log("rejected last", last["number"])
h3_test_flag.disarm(10)
json.dump({"tag": tag, "clip": clip, "results": results, "final": latest()}, open(out, "w"), ensure_ascii=False, indent=1)
