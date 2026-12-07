"""C1: latency through the real MCP stdio server.  cold (no workers) / hot GPU / hot GPU no-rerank / CPU fallback (while img-gen runs)."""
import subprocess, json, time, sys, os, statistics, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import wq
E = "/mnt/c/ai_projects/workstation_ops/m14/m14_4/evidence"
G = json.load(open("/mnt/c/ai_projects/workstation_ops/m14/m14_1/queries_gold.json"))["queries"]
QS = [q["query"] for q in G if q["type"] in ("text", "zh_to_en")]
class Mcp:
    def __init__(s):
        s.t0 = time.time(); s.p = subprocess.Popen(["/mnt/c/ai_tools/rag/rag-mcp/rag-mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True); s.i = 0
        s.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "c1", "version": "0"}}); s.init_s = time.time() - s.t0
    def rpc(s, m, params):
        s.i += 1; s.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": s.i, "method": m, "params": params}) + "\n"); s.p.stdin.flush(); return json.loads(s.p.stdout.readline())
    def search(s, q, **kw):
        t = time.time(); r = s.rpc("tools/call", {"name": "rag_search", "arguments": {"query": q, **kw}}); dt = time.time() - t
        j = json.loads(r["result"]["content"][0]["text"]); return dt, j
    def close(s): s.p.stdin.close(); s.p.wait(5)
def pct(v, p): v = sorted(v); return round(v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))], 3)
def stats(v): return {"n": len(v), "p50": pct(v, 50), "p95": pct(v, 95), "max": round(max(v), 3), "mean": round(statistics.mean(v), 3)}
def quit_workers():
    for s in (wq_sock for wq_sock in ("/run/user/1000/rag-qworker-gpu.sock", "/run/user/1000/rag-qworker-cpu.sock")):
        if os.path.exists(s):
            try: wq.q(s, {"op": "quit"}, 5)
            except Exception: pass
    time.sleep(2)
phase = sys.argv[1]; out = {}
if phase == "gpu":
    quit_workers()
    m = Mcp(); dt, j = m.search("I am starving", media="audio")      # cold: server + worker spawn + model load + first query
    out["cold_first_query_s"] = round(dt, 2); out["cold_mode"] = j["mode"]; out["cold_notes"] = j["notes"]; out["mcp_server_init_s"] = round(m.init_s, 3)
    hot, hot_nr = [], []
    for q in QS * 1:
        dt, j = m.search(q, k=5); hot.append(dt); assert j["mode"] == "gpu", j["mode"]
    out["hot_gpu_rerank_auto"] = stats(hot)
    for q in QS:
        dt, j = m.search(q, k=5, rerank=False); hot_nr.append(dt)
    out["hot_gpu_no_rerank"] = stats(hot_nr); out["hot_embed_only_s_last"] = j["timing"]
    # worker-side numbers
    r = wq.q("/run/user/1000/rag-qworker-gpu.sock", {"op": "search", "query": "x", "k": 1, "rerank": True}); out["gpu_worker"] = {k: r[k] for k in ("worker_rss_gib", "torch_max_alloc_mib")}
    m.close()
elif phase == "cpu":
    quit_workers()
    imgdir = E + "/C1_cpu_img"; os.makedirs(imgdir, exist_ok=True)
    t_img = time.time()
    img = subprocess.Popen(["img-gen", "--engine", "qwen-turbo", "--prompt", "a red kite over a quiet harbor at dawn, 3D animated film style, C1 cpu fallback test", "--n", "3", "--seed", "8801", "--size", "1024x1024", "--out", imgdir, "--name", "c1"],
                           stdout=open(E + "/C1_imggen.log", "w"), stderr=subprocess.STDOUT)
    m = Mcp(); lat, rows = [], []; peaks = {"rss": 0, "memavail_min": 99}
    t_end = time.time() + 600; busy_seen = False
    i = 0
    while img.poll() is None and time.time() < t_end:
        q = QS[i % len(QS)]; i += 1
        st = json.loads(subprocess.check_output(["gpu-lease", "status", "--json"]))
        dt, j = m.search(q, k=5)
        lat.append(dt); rows.append({"q": q[:40], "s": round(dt, 3), "mode": j["mode"], "comfy": st["comfy"]["state"], "notes": j["notes"][:2], "rss": j.get("worker_rss_gib") if "worker_rss_gib" in j else None})
        time.sleep(0.5)
    rc = img.wait()
    out["imggen_rc"] = rc; out["imggen_seconds"] = round(time.time() - t_img, 1); out["images"] = sorted(glob.glob(imgdir + "/*.png"))
    during = [r for r in rows if r["comfy"] == "busy"]
    out["queries_total"] = len(rows); out["queries_during_comfy_busy"] = len(during); out["modes_during_busy"] = sorted({r["mode"] for r in during})
    out["cpu_first_query_s"] = rows[0]["s"]; cold = [r["s"] for r in rows[1:]]
    out["cpu_warm"] = stats(cold) if cold else None
    out["cpu_during_busy_warm"] = stats([r["s"] for r in during[1:]]) if len(during) > 2 else None
    r = wq.q("/run/user/1000/rag-qworker-cpu.sock", {"op": "ping"}); out["cpu_worker_rss_gib"] = r["rss_gib"]; out["oneshot"] = r["oneshot"]
    out["mem_available_gib"] = round(int([l for l in open("/proc/meminfo") if l.startswith("MemAvailable")][0].split()[1]) / 2**20, 1)
    json.dump(rows, open(E + "/C1_cpu_rows.json", "w"), indent=1, ensure_ascii=False); m.close()
json.dump(out, open(E + f"/C1_{phase}.json", "w"), indent=1, ensure_ascii=False); print(json.dumps(out, indent=1, ensure_ascii=False))
