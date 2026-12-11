"""Per-CLI first-request prompt_tokens at profile coding vs full (difference = tool/MCP overhead of the full profile in that CLI)."""
import json, os, subprocess, time, urllib.request, sys
def last():
    d = json.load(urllib.request.urlopen("http://127.0.0.1:8080/metrics", timeout=10)); return d["requests"][0]
CLIS = {"claude-local": ["claude-local", "-p", "reply with the single word ok"],
        "pi-local": ["pi-local", "-p", "reply with the single word ok"],
        "omp-local": ["omp-local", "-p", "reply with the single word ok"],
        "hermes-local": ["hermes-local", "chat", "-q", "reply with the single word ok"]}
only = sys.argv[1:] or list(CLIS)
out = {}
for name in only:
    out[name] = {}
    for prof in ("coding", "full"):
        env = dict(os.environ, MCP_PROFILE=prof, REAL_DESKTOP_ACK="1")
        if prof == "full": subprocess.run(["/mnt/c/ai_tools/real-desktop/real-enable", name], capture_output=True)
        t0 = time.time(); seen = last()["time"]; ok = None; first = None
        try:
            p = subprocess.run(CLIS[name], env=env, capture_output=True, text=True, timeout=240, cwd=os.path.expanduser("~/agent_real_test_repo"), stdin=subprocess.DEVNULL); ok = p.returncode
        except subprocess.TimeoutExpired: ok = "timeout"
        d = json.load(urllib.request.urlopen("http://127.0.0.1:8080/metrics", timeout=10))["requests"]
        new = [r for r in d if r["time"] > seen]
        first = min(new, key=lambda r: r["time"])["prompt_tokens"] if new else None
        out[name][prof] = {"rc": ok, "first_request_prompt_tokens": first, "requests": len(new), "seconds": round(time.time() - t0, 1)}
        subprocess.run(["/mnt/c/ai_tools/real-desktop/real-enable", "--off", name], capture_output=True)
    c, f = out[name]["coding"]["first_request_prompt_tokens"], out[name]["full"]["first_request_prompt_tokens"]
    out[name]["full_minus_coding"] = (f - c) if c and f else None
    print(name, json.dumps(out[name]))
json.dump(out, open("result_cli_tokens.json", "w"), indent=1)
