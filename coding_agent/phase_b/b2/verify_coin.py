"""B2c 5e independent verification (not the agent's self-report): re-run godot_check/godot_test/godot_screenshot on the agent's worktree + read gate.json + inspect the diff."""
import asyncio, glob, json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from game_client import client, call, final
tid = sys.argv[1]; ROOT = "/mnt/c/ai_projects/.agent_worktrees/godot_repo"; wt = f"{ROOT}/{tid}"
out = {"task_id": tid, "worktree": wt}
gp = sorted(glob.glob(f"{ROOT}/.agent/{tid}/attempt_*/gate.json"))
if gp:
    g = json.load(open(gp[-1])); out["gate"] = {"file": gp[-1], "verdict": g["verdict"], "checks": g["checks"], "reasons": g["reasons"], "agent_tests": g.get("agent_tests"), "warnings": g.get("warnings"), "tests_now": {k: g["tests_now"].get(k) for k in ("passed", "failed", "errors", "bad")}}
base = json.load(open(f"{ROOT}/.agent/{tid}/baseline.json"))["base_commit"]
out["diff_stat"] = subprocess.run(["git", "diff", "--stat", base], cwd=wt, capture_output=True, text=True).stdout.strip().splitlines()
out["untracked"] = subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=wt, capture_output=True, text=True).stdout.split()
out["commits_since_base"] = subprocess.run(["git", "rev-list", "--count", f"{base}..HEAD"], cwd=wt, capture_output=True, text=True).stdout.strip()
async def main():
    async with client("verify") as c:
        out["check"] = await call(c, "godot_check", {"project": wt, "job": "v" + tid[-10:].replace("_", "-")})
        out["test"] = await call(c, "godot_test", {"project": wt, "job": "v" + tid[-10:].replace("_", "-")})
        out["screenshot"] = await final(c, await call(c, "godot_screenshot", {"project": wt, "job": "v" + tid[-10:].replace("_", "-"), "frames": 30}))
asyncio.run(main())
t = out["test"]; names = [x["name"] for x in t.get("tests", [])]
out["coin_tests"] = [n for n in names if "coin" in n.lower()]
sc = out["screenshot"]
out["success"] = bool(out.get("gate", {}).get("verdict") == "PASS" and out["check"].get("verdict") == "PASS" and t.get("verdict") == "PASS" and t.get("passed", 0) >= 5 and out["coin_tests"]
                      and sc.get("verdict") == "PASS" and sc.get("renderer", {}).get("adapter"))
brief = {k: out[k] for k in ("task_id", "diff_stat", "untracked", "coin_tests", "success")}
brief["gate"] = {k: out.get("gate", {}).get(k) for k in ("verdict", "checks", "reasons", "agent_tests", "warnings")}
brief["check"] = {k: out["check"].get(k) for k in ("verdict", "issues")}; brief["test"] = {k: t.get(k) for k in ("verdict", "passed", "failed", "issues")}
brief["screenshot"] = {k: sc.get(k) for k in ("verdict", "renderer", "checks", "screenshot", "problems")}
print(json.dumps(brief, indent=1, ensure_ascii=False)); json.dump(out, open(f"coin_verify_{tid}.json", "w"), indent=1, ensure_ascii=False)
