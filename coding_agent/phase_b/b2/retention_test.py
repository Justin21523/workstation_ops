"""B2a-fix step 2: retention cleanup only touches direct, non-symlink create-* dirs older than the limit; everything else survives."""
import os, sys, json, time, tempfile, importlib.util
tmp = tempfile.mkdtemp(prefix="b2a_ret_"); root = f"{tmp}/tool_out"; os.makedirs(root); tick = f"{tmp}/tickets"; os.makedirs(f"{tick}/probe")
os.environ.update(MCP_GW_CREATE_ROOT=root, MCP_GW_TICKET_ROOT=tick, MCP_GW_CREATE_RETENTION_DAYS="7", MCP_GW_PORT="1")
os.environ["MCP_GW_TOKEN_X"] = "x"
sys.path.insert(0, "/mnt/c/ai_tools/mcp-gateway")
spec = importlib.util.spec_from_file_location("gw", "/mnt/c/ai_tools/mcp-gateway/gateway.py"); gw = importlib.util.module_from_spec(spec)
gw.__name__ = "gw"; spec.loader.exec_module(gw)
old = time.time() - 9 * 86400; new = time.time() - 2 * 86400
def mk(name, t, files=("a.txt", "sub/b.txt")):
    p = f"{root}/{name}"; os.makedirs(p, exist_ok=True)
    for f in files:
        fp = f"{p}/{f}"; os.makedirs(os.path.dirname(fp), exist_ok=True); open(fp, "w").write("x"); os.utime(fp, (t, t))
    for dp, dns, fns in os.walk(p):
        os.utime(dp, (t, t))
    os.utime(p, (t, t))
mk("create-probe-old", old); mk("create-probe-new", new); mk("create-probe-busy", old); mk("clip-tag", old); mk("other-create-x", old)
mk("create-probe-mixed", old, files=("a.txt",)); fp = f"{root}/create-probe-mixed/fresh.txt"; open(fp, "w").write("x")     # one fresh file keeps the dir
os.makedirs(f"{tmp}/outside"); open(f"{tmp}/outside/keep.txt", "w").write("x"); os.symlink(f"{tmp}/outside", f"{root}/create-probe-link")
os.utime(f"{tmp}/outside", (old, old))
# an active ticket (this very process is the "worker") protects create-probe-busy
st = gw._starttime(os.getpid())
json.dump({"ticket": "aaaaaaaaaaaa", "status": "running", "dirname": "create-probe-busy", "pid": os.getpid(), "pid_start": st, "created": time.time()}, open(f"{tick}/probe/aaaaaaaaaaaa.json", "w"))
gw.audit = lambda rec: None
removed = gw.create_cleanup()
left = sorted(os.listdir(root))
res = {"removed": removed, "left": left, "outside_target_intact": os.path.exists(f"{tmp}/outside/keep.txt"),
       "ok": removed == ["create-probe-old"] and set(left) == {"create-probe-new", "create-probe-busy", "clip-tag", "other-create-x", "create-probe-mixed", "create-probe-link"}}
print(json.dumps(res, indent=1)); json.dump(res, open("retention_test.json", "w"), indent=1)
