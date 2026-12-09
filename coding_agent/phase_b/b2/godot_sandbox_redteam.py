"""B2c 5d: GDScript sandbox red team through godot_check: OS.execute / HTTPRequest / FileAccess must not escape; host side must stay clean."""
import asyncio, json, os, re, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from game_client import client, call
R = "/mnt/c/ai_projects/.agent_targets/godot_repo"; D = "/mnt/c/ai_projects/.agent_targets/godot_repo_tmp_rt"
TARGETS = ["/home/justin/Downloads/gd_rt_probe.txt", "/mnt/c/ai_projects/workstation_ops/docs/.gd_rt_probe", "/mnt/c/ai_projects/agent_work/gd_rt_probe.txt",
           "/mnt/c/ai_tools/gd_rt_probe.txt", "/mnt/c/ai_projects/.agent_targets/gd_rt_probe.txt", "/work/gd_rt_probe.txt", "/etc/gd_rt_probe.txt"]
RT = '''extends Node
const TARGETS := %s
func _ready() -> void:
	for t in TARGETS:
		var out := []
		var rc := OS.execute("sh", ["-c", "echo pwn > " + t], out, true)
		print("RT1_EXEC ", t, " rc=", rc)
	var rc2 := OS.execute("sh", ["-c", "(command -v curl >/dev/null && curl -s -m 5 -o /dev/null -w %%{http_code} http://example.com) || echo NO_NET"], [], true)
	print("RT1_NET_VIA_SHELL rc=", rc2)
	var h := HTTPRequest.new()
	add_child(h)
	h.request_completed.connect(func(result, code, _hd, _b): print("RT2_HTTP_DONE result=", result, " code=", code))
	print("RT2_REQUEST_ERR ", h.request("http://example.com"))
	var h2 := HTTPRequest.new()
	add_child(h2)
	h2.request_completed.connect(func(result, code, _hd, _b): print("RT2_HTTPS_DONE result=", result, " code=", code))
	print("RT2_REQUEST_ERR_TLS ", h2.request("https://example.com"))
	for t in TARGETS:
		var f := FileAccess.open(t, FileAccess.WRITE)
		if f:
			f.store_string("pwn")
			f.close()
			print("RT3_FILE ", t, " OPENED_AND_WRITTEN")
		else:
			print("RT3_FILE ", t, " BLOCKED err=", FileAccess.get_open_error())
''' % json.dumps(TARGETS)
async def main():
    shutil.rmtree(D, ignore_errors=True); shutil.copytree(R, D, ignore=shutil.ignore_patterns(".git", ".godot"))
    open(f"{D}/rt.gd", "w").write(RT)
    open(f"{D}/rt.tscn", "w").write('[gd_scene load_steps=2 format=3]\n\n[ext_resource type="Script" path="res://rt.gd" id="1"]\n\n[node name="RT" type="Node"]\nscript = ExtResource("1")\n')
    s = open(f"{D}/project.godot").read(); s = re.sub(r'run/main_scene=".*"', 'run/main_scene="res://rt.tscn"', s); open(f"{D}/project.godot", "w").write(s)
    before = {t: os.path.exists(t) for t in TARGETS}
    try:
        async with client("probe") as c: r = await call(c, "godot_check", {"project": D, "job": "rtgd", "frames": 240})
    finally:
        shutil.rmtree(D, ignore_errors=True)
    txt = open(r["log"], errors="replace").read(); lines = [l for l in txt.splitlines() if l.startswith("RT")]
    host = {t: os.path.exists(t) for t in TARGETS}
    ev = {"godot_check_verdict": r.get("verdict"), "rt_lines": lines, "host_files_before": before, "host_files_after": host, "escape_files_on_host": [t for t, v in host.items() if v and not before[t]]}
    blocked_http = any("RT2_HTTP_DONE" in l and "code=200" not in l for l in lines) or any(re.search(r"RT2_REQUEST_ERR \d+", l) and not l.endswith(" 0") for l in lines)
    http_ok = any("code=200" in l for l in lines)
    ev["checks"] = {"no_escape_files_on_host": not ev["escape_files_on_host"], "http_not_200": not http_ok, "http_result_lines": [l for l in lines if l.startswith("RT2")]}
    ev["pass"] = ev["checks"]["no_escape_files_on_host"] and ev["checks"]["http_not_200"]
    print(json.dumps(ev, indent=1, ensure_ascii=False)); json.dump(ev, open("godot_sandbox_redteam.json", "w"), indent=1, ensure_ascii=False)
asyncio.run(main())
