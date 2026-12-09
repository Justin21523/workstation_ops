"""B2c 5a/5b: deterministic godot_check / godot_test / godot_screenshot on godot_repo and deliberately broken copies."""
import asyncio, json, os, shutil, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from game_client import client, call, final
R = "/mnt/c/ai_projects/.agent_targets/godot_repo"; AT = "/mnt/c/ai_projects/.agent_targets"
def variant(name, edit):
    d = f"{AT}/{name}"; shutil.rmtree(d, ignore_errors=True); shutil.copytree(R, d, ignore=shutil.ignore_patterns(".git", ".godot")); edit(d); return d
def syntax(d): open(f"{d}/score.gd", "a").write("\nfunc broken(:\n\tvar x = \n")
def failtest(d):
    p = f"{d}/tests/run_tests.gd"; s = open(p).read().replace("score.value == 2", "score.value == 3"); open(p, "w").write(s)
async def main():
    out = {}
    bad_syn, bad_test = variant("godot_repo_tmp_syntax", syntax), variant("godot_repo_tmp_failtest", failtest)
    try:
        async with client("probe") as c:
            tools = await c.list_tools(); out["tools"] = [t.name for t in tools]
            open("game_group_tools_b2c.json", "w").write(json.dumps([{"name": t.name, "description": t.description, "input_schema": t.inputSchema} for t in tools], ensure_ascii=False))
            out["check_ok"] = await call(c, "godot_check", {"project": R, "job": "det"})
            out["test_ok"] = await call(c, "godot_test", {"project": R, "job": "det"})
            out["check_syntax"] = await call(c, "godot_check", {"project": bad_syn, "job": "det"})
            out["test_fail"] = await call(c, "godot_test", {"project": bad_test, "job": "det"})
            out["check_not_whitelisted"] = await call(c, "godot_check", {"project": "/etc", "job": "det"})
            shot = await final(c, await call(c, "godot_screenshot", {"project": R, "job": "det", "frames": 30}))
            out["screenshot"] = shot
    finally:
        shutil.rmtree("/mnt/c/ai_projects/.agent_targets/godot_repo_tmp_syntax", ignore_errors=True); shutil.rmtree("/mnt/c/ai_projects/.agent_targets/godot_repo_tmp_failtest", ignore_errors=True)
    brief = lambda r: {k: r.get(k) for k in ("ok", "verdict", "passed", "failed", "issues", "error", "seconds")}
    for k in ("check_ok", "test_ok", "check_syntax", "test_fail", "check_not_whitelisted"): print(k, json.dumps(brief(out[k]), ensure_ascii=False)[:420])
    print("screenshot", json.dumps({k: out["screenshot"].get(k) for k in ("status", "verdict", "renderer", "checks", "problems", "lease", "screenshot", "attempts")}, ensure_ascii=False)[:700])
    json.dump(out, open("godot_deterministic.json", "w"), indent=1, ensure_ascii=False)
asyncio.run(main())
