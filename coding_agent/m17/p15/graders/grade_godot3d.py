#!/usr/bin/env python3
"""Host-side immutable grader for M17 P1-5 Task A (3D Godot 4.7 game).

Runs static hygiene, .uid verification, headless godot_check, res://tests/run_tests.gd,
and an injected live 3D simulation probe inside an isolated agent-exec sandbox.
Never modifies the target project directory.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

GODOT = "/mnt/c/ai_tools/godot/current/Godot_v4.7.2-stable_linux.x86_64"
TOOL_OUT = "/mnt/c/ai_projects/agent_work/tool_out"
AGENT_EXEC = "/usr/local/sbin/agent-exec"
GODOT_ERR = re.compile(r"SCRIPT ERROR|Parse Error|Failed to load script|Cannot open file 'res://")
EXT_RES = re.compile(r'\[ext_resource\b[^\]]*\]')
BENIGN = re.compile(
    r"Could not create directory|user data dir|app_userdata|user://logs|editor settings|"
    r"empty path|ALSA|alsa|audio driver|XDG_RUNTIME_DIR|rotate_file|make_dir_recursive|"
    r"Failed to open log file|zenity|D-Bus|session bus|PipeWire",
    re.I,
)

PROBE_GD = r'''extends SceneTree

var _step := 0
var _scene: Node = null
var _results := {}
var _player: CharacterBody3D = null
var _camera: Camera3D = null
var _coins: Array = []
var _hazards: Array = []
var _cam_start := Vector3.ZERO
var _coin_rots := []
var _hazard_pos := []
var _player_start := Vector3.ZERO
var _jumped_peak := -9999.0
var _moved_ok := false
var _hud_before := ""

func _walk(n: Node, out: Array) -> void:
	out.append(n)
	for c in n.get_children():
		_walk(c, out)

func _hud_text(root: Node) -> String:
	var all := []
	_walk(root, all)
	var parts := []
	for n in all:
		if n is Label or n is RichTextLabel:
			var t: String = str(n.get("text"))
			if t.strip_edges() != "":
				parts.append(t.strip_edges())
	return " | ".join(parts)

func _is_red_material(mat: Material) -> bool:
	if mat is StandardMaterial3D:
		var c: Color = mat.albedo_color
		return c.r >= 0.45 and c.r > c.g * 1.35 and c.r > c.b * 1.35
	return false

func _node_has_red(node: Node) -> bool:
	var all := []
	_walk(node, all)
	for n in all:
		if n is MeshInstance3D:
			var mi := n as MeshInstance3D
			if mi.material_override and _is_red_material(mi.material_override):
				return true
			if mi.mesh:
				for si in range(mi.mesh.get_surface_count()):
					var m: Material = mi.get_active_material(si)
					if m and _is_red_material(m):
						return true
		elif n is CSGPrimitive3D or n is CSGShape3D:
			var m: Variant = n.get("material")
			if m is Material and _is_red_material(m):
				return true
	return false

func _find_coins(all: Array) -> Array:
	var grp := get_nodes_in_group("coins")
	if grp.size() > 0:
		return grp
	var out := []
	for n in all:
		if n is Node3D:
			var nm: String = n.name.to_lower()
			var sp := ""
			if n.get_script():
				sp = str(n.get_script().resource_path).to_lower()
			if ("coin" in nm or "coin" in sp) and not (n.get_parent() and ("coin" in n.get_parent().name.to_lower())):
				out.append(n)
	return out

func _find_hazards(all: Array) -> Array:
	var grp := get_nodes_in_group("hazards")
	if grp.size() > 0:
		return grp
	var out := []
	for n in all:
		if n is Node3D:
			var nm: String = n.name.to_lower()
			var sp := ""
			if n.get_script():
				sp = str(n.get_script().resource_path).to_lower()
			if "hazard" in nm or "patrol" in nm or "danger" in nm or "enemy" in nm or "hazard" in sp or "patrol" in sp:
				if not (n.get_parent() and ("hazard" in n.get_parent().name.to_lower() or "patrol" in n.get_parent().name.to_lower())):
					out.append(n)
	return out

func _find_player(all: Array) -> CharacterBody3D:
	var grp := get_nodes_in_group("player")
	for n in grp:
		if n is CharacterBody3D:
			return n
	for n in all:
		if n is CharacterBody3D:
			return n
	return null

func _press_key(code: Key, pressed: bool) -> void:
	var ev := InputEventKey.new()
	ev.keycode = code
	ev.physical_keycode = code
	ev.pressed = pressed
	Input.parse_input_event(ev)

func _set_actions(prefixes: Array, pressed: bool) -> void:
	for act in InputMap.get_actions():
		var s: String = str(act).to_lower()
		for p in prefixes:
			if p in s:
				if pressed:
					Input.action_press(act)
				else:
					Input.action_release(act)

func _initialize() -> void:
	var main_path := str(ProjectSettings.get_setting("application/run/main_scene", ""))
	if main_path == "" or not ResourceLoader.exists(main_path):
		print("PROBE_FAIL main_scene missing: ", main_path)
		quit(2)
		return
	var packed := load(main_path) as PackedScene
	if not packed:
		print("PROBE_FAIL cannot load main_scene: ", main_path)
		quit(2)
		return
	_scene = packed.instantiate()
	root.add_child(_scene)

func _physics_process(_delta: float) -> bool:
	_step += 1
	if _step == 3:
		var all := []
		_walk(_scene, all)
		var static_count := 0
		var light_count := 0
		for n in all:
			if n is StaticBody3D or (n is CSGShape3D and n.get("use_collision")):
				static_count += 1
			if n is Light3D:
				light_count += 1
			if n is Camera3D and _camera == null:
				_camera = n
		_player = _find_player(all)
		_coins = _find_coins(all)
		_hazards = _find_hazards(all)
		_results["scene_3d"] = (_scene is Node3D) and static_count >= 2 and light_count >= 1 and _camera != null
		_results["static_count"] = static_count
		_results["light_count"] = light_count
		_results["has_camera"] = _camera != null
		_results["has_player"] = _player != null
		_results["coin_count"] = _coins.size()
		_results["hazard_count"] = _hazards.size()
		var red_count := 0
		for h in _hazards:
			if h is Node3D:
				if _node_has_red(h):
					red_count += 1
				_hazard_pos.append((h as Node3D).global_position)
		_results["red_hazard_count"] = red_count
		for c in _coins:
			var r_vec := Vector3.ZERO
			if c is Node3D:
				var c3 := c as Node3D
				r_vec = c3.rotation
				for ch in c3.get_children():
					if ch is Node3D:
						r_vec += (ch as Node3D).rotation
			_coin_rots.append(r_vec)
		if _camera:
			_cam_start = _camera.global_position
		if _player:
			_player_start = _player.global_position
		_hud_before = _hud_text(_scene)
		_results["hud_before"] = _hud_before

	elif _step == 18:
		# Check coin rotation + hazard patrol movement + gravity settle
		var rot_moved := 0
		for i in range(_coins.size()):
			var c: Node = _coins[i]
			if is_instance_valid(c) and c is Node3D:
				var c3 := c as Node3D
				var r_vec: Vector3 = c3.rotation
				for ch in c3.get_children():
					if ch is Node3D:
						r_vec += (ch as Node3D).rotation
				if r_vec.distance_to(_coin_rots[i]) > 0.01:
					rot_moved += 1
		var haz_moved := 0
		for i in range(_hazards.size()):
			var h: Node = _hazards[i]
			if is_instance_valid(h) and h is Node3D:
				var h3 := h as Node3D
				if h3.global_position.distance_to(_hazard_pos[i]) > 0.03:
					haz_moved += 1
		_results["rotating_coins"] = rot_moved
		_results["moving_hazards"] = haz_moved
		if _player:
			_results["player_on_ground"] = _player.global_position.y > -5.0
			_player_start = _player.global_position
			# Start moving right / forward
			_press_key(KEY_D, true)
			_set_actions(["right", "ui_right"], true)

	elif _step == 35:
		_press_key(KEY_D, false)
		_set_actions(["right", "ui_right"], false)
		if _player:
			var dx := Vector2(_player.global_position.x - _player_start.x, _player.global_position.z - _player_start.z).length()
			_results["move_dist"] = dx
			_moved_ok = dx > 0.1
			if _camera:
				_results["cam_follow_dist"] = _camera.global_position.distance_to(_cam_start)
			# Trigger jump
			_jumped_peak = _player.global_position.y
			_press_key(KEY_SPACE, true)
			_set_actions(["jump", "ui_accept"], true)

	elif _step >= 36 and _step <= 55:
		if _player and _player.global_position.y > _jumped_peak:
			_jumped_peak = _player.global_position.y
		if _step == 40:
			_press_key(KEY_SPACE, false)
			_set_actions(["jump", "ui_accept"], false)

	elif _step == 56:
		if _player:
			_results["jump_rise"] = _jumped_peak - _player_start.y
			_results["landed_y"] = _player.global_position.y
		# Check HUD keywords
		var hl := _hud_before.to_lower()
		_results["hud_has_score"] = ("score" in hl) or ("pts" in hl)
		_results["hud_has_hp"] = ("hp" in hl) or ("health" in hl) or ("life" in hl) or ("lives" in hl)
		_results["hud_has_coins"] = ("coin" in hl) or ("left" in hl) or ("remain" in hl) or ("/" in hl)
		# Check win/lose/restart methods or states exist on scene/controller
		var has_restart := _scene.has_method("restart") or _scene.has_method("reset_game") or _scene.has_method("_restart") or _scene.has_method("restart_game")
		var has_win_lose := false
		for n in [_scene] + _scene.get_children():
			if n.has_method("restart") or n.has_method("restart_game") or n.has_method("reset_game"):
				has_restart = true
			if n.has_method("take_damage") or n.has_method("_on_hazard_hit") or n.has_method("game_over") or n.has_method("trigger_game_over") or n.has_method("on_player_hit"):
				has_win_lose = true
		_results["has_restart_api"] = has_restart
		_results["has_damage_or_gameover_api"] = has_win_lose
		print("PROBE_JSON ", JSON.stringify(_results))
		quit(0)
	return false
'''


def sh(cmd, cwd=None, timeout=120):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)


def run_sandbox(src_dir, steps, inject_probe=False, timeout=180):
    name = "godot-grade-" + hashlib.sha1(f"{src_dir}{time.time()}".encode()).hexdigest()[:10]
    host = os.path.join(TOOL_OUT, name)
    outs = []
    try:
        shutil.copytree(src_dir, host, symlinks=False, ignore=shutil.ignore_patterns(".git", ".godot", "*.pyc"))
        if inject_probe:
            with open(os.path.join(host, "_host_grade_probe.gd"), "w", encoding="utf-8") as f:
                f.write(PROBE_GD)
        sh(["setfacl", "-R", "-m", "u:agent:rwx", host])
        sh(["setfacl", "-R", "-d", "-m", "u:agent:rwx", host])
        for argv in steps:
            a = [x.replace("{P}", f"/work/tool_out/{name}") for x in argv]
            try:
                p = subprocess.run(
                    ["sudo", "-n", AGENT_EXEC, "--ro", "--rw-dir", name, "--timeout", str(timeout), "--",
                     "/usr/bin/env", f"HOME=/work/tool_out/{name}", "MESA_SHADER_CACHE_DISABLE=true", GODOT] + a,
                    capture_output=True, text=True, timeout=timeout + 30, stdin=subprocess.DEVNULL,
                )
                outs.append((p.returncode, p.stdout, p.stderr))
            except subprocess.TimeoutExpired:
                outs.append((-9, "", "TIMEOUT"))
    finally:
        shutil.rmtree(host, ignore_errors=True)
        if os.path.exists(host):
            sh(["sudo", "-n", "rm", "-rf", host])
    return outs


def parse_issues(text):
    out = []
    for l in text.splitlines():
        m = re.match(r"\s*(SCRIPT ERROR|ERROR):\s*(.*)$", l)
        if m and not BENIGN.search(l):
            msg = m.group(2).strip()
            if not msg.startswith("Failed to load script"):
                out.append(f"{m.group(1)}: {msg[:200]}")
    return sorted(set(out))


def check_uids(proj):
    probs = []
    gd_files = []
    uid_files = {}
    hdr_uids = {}
    for d, dn, fn in os.walk(proj):
        dn[:] = [x for x in dn if x not in (".git", ".godot")]
        for f in fn:
            rel = os.path.relpath(os.path.join(d, f), proj)
            full = os.path.join(d, f)
            if f.endswith((".gd", ".gdshader")) and not f.startswith("_host_grade_"):
                gd_files.append(rel)
            elif f.endswith(".uid"):
                uid_files[rel] = open(full, errors="replace").read().strip()
            elif f.endswith((".tscn", ".tres")):
                txt = open(full, errors="replace").read()
                hm = re.match(r'\s*\[gd_(?:scene|resource)\b[^\]]*\buid="(uid://[a-z0-9]+)"', txt)
                if hm:
                    hdr_uids[rel] = hm.group(1)
    for f in gd_files:
        u = uid_files.get(f + ".uid", "")
        if not u.startswith("uid://"):
            probs.append(f"missing or invalid .uid for {f}")
    known = set(uid_files.values()) | set(hdr_uids.values())
    for d, dn, fn in os.walk(proj):
        dn[:] = [x for x in dn if x not in (".git", ".godot")]
        for f in fn:
            if not f.endswith((".tscn", ".tres")):
                continue
            rel = os.path.relpath(os.path.join(d, f), proj)
            txt = open(os.path.join(d, f), errors="replace").read()
            for m in EXT_RES.findall(txt):
                u = re.search(r'uid="(uid://[a-z0-9]+)"', m)
                p = re.search(r'path="res://([^"]+)"', m)
                if not u or not p:
                    continue
                uv, pv = u.group(1), p.group(1)
                if not os.path.exists(os.path.join(proj, pv)):
                    probs.append(f"{rel}: missing ext_resource res://{pv}")
                    continue
                actual = uid_files.get(pv + ".uid") or hdr_uids.get(pv)
                if actual and actual != uv:
                    probs.append(f"{rel}: uid mismatch for res://{pv} ({uv} != {actual})")
                elif not actual and uv not in known:
                    probs.append(f"{rel}: unknown uid {uv} for res://{pv}")
    return gd_files, probs


def grade(proj):
    proj = os.path.realpath(proj)
    res = {"project": proj, "checks": {}, "details": {}, "reasons": []}

    def fail(k, msg):
        res["checks"][k] = False
        res["reasons"].append(f"{k}: {msg}")

    # 1. Repo & multi-file structure
    gi = os.path.join(proj, ".gitignore")
    gi_ok = os.path.isfile(gi) and ".godot" in open(gi, errors="replace").read()
    tracked = sh(["git", "ls-files"], cwd=proj).stdout.splitlines() if os.path.isdir(os.path.join(proj, ".git")) else []
    godot_tracked = [t for t in tracked if t == ".godot" or t.startswith(".godot/")]
    pg_ok = os.path.isfile(os.path.join(proj, "project.godot"))
    gd_files, uid_probs = check_uids(proj)
    non_test_gd = [f for f in gd_files if not f.startswith("tests/")]
    res["details"]["gd_files"] = gd_files
    if not gi_ok or godot_tracked or not pg_ok or len(non_test_gd) < 4:
        fail("structure", f"gitignore={gi_ok} godot_tracked={len(godot_tracked)} project.godot={pg_ok} non_test_gd={len(non_test_gd)}")
    else:
        res["checks"]["structure"] = True

    if uid_probs:
        fail("uids", "; ".join(uid_probs[:6]))
    else:
        res["checks"]["uids"] = True

    if not os.path.isfile(os.path.join(proj, "tests/run_tests.gd")):
        fail("tests_exist", "missing tests/run_tests.gd")
        res["verdict"] = "FAIL"
        return res
    res["checks"]["tests_exist"] = True

    # 2. Headless import + main scene run + run_tests.gd + live probe
    steps = [
        ["--headless", "--path", "{P}", "--import"],
        ["--headless", "--path", "{P}", "--quit-after", "60"],
        ["--headless", "--path", "{P}", "--script", "res://tests/run_tests.gd"],
        ["--headless", "--path", "{P}", "--script", "res://_host_grade_probe.gd"],
    ]
    outs = run_sandbox(proj, steps, inject_probe=True, timeout=180)
    (rc_imp, out_imp, err_imp), (rc_chk, out_chk, err_chk), (rc_tst, out_tst, err_tst), (rc_prb, out_prb, err_prb) = outs

    chk_issues = parse_issues(out_imp + "\n" + err_imp + "\n" + out_chk + "\n" + err_chk)
    if rc_chk != 0 or chk_issues:
        fail("godot_check", f"rc={rc_chk} issues={chk_issues[:4]}")
    else:
        res["checks"]["godot_check"] = True

    tst_txt = out_tst + "\n" + err_tst
    tst_issues = parse_issues(tst_txt)
    passed_tests = re.findall(r"^PASS (.+)$", tst_txt, re.M)
    failed_tests = re.findall(r"^FAIL (.+)$", tst_txt, re.M)
    res["details"]["agent_tests"] = {"passed": passed_tests, "failed": failed_tests, "rc": rc_tst}
    if rc_tst != 0 or len(passed_tests) < 6 or failed_tests or tst_issues:
        fail("run_tests", f"rc={rc_tst} passed={len(passed_tests)} failed={len(failed_tests)} issues={tst_issues[:3]}")
    else:
        res["checks"]["run_tests"] = True

    # 3. Parse live 3D simulation probe
    prb_txt = out_prb + "\n" + err_prb
    m = re.search(r"PROBE_JSON\s+(\{.*\})", prb_txt)
    if rc_prb != 0 or not m:
        fail("live_probe", f"rc={rc_prb} probe_out={prb_txt[-300:]}")
    else:
        pj = json.loads(m.group(1))
        res["details"]["probe"] = pj
        sub_fails = []
        if not pj.get("scene_3d"):
            sub_fails.append(f"3D scene incomplete (static={pj.get('static_count')}, lights={pj.get('light_count')}, cam={pj.get('has_camera')})")
        if not pj.get("has_player") or not pj.get("player_on_ground") or pj.get("move_dist", 0) <= 0.1 or pj.get("jump_rise", 0) <= 0.05:
            sub_fails.append(f"player ctrl failed (player={pj.get('has_player')}, ground={pj.get('player_on_ground')}, move={pj.get('move_dist')}, jump={pj.get('jump_rise')})")
        if pj.get("cam_follow_dist", 0) <= 0.05:
            sub_fails.append(f"camera did not follow player (delta={pj.get('cam_follow_dist')})")
        if pj.get("coin_count", 0) < 5 or pj.get("rotating_coins", 0) < 5:
            sub_fails.append(f"need >=5 rotating coins (count={pj.get('coin_count')}, rotating={pj.get('rotating_coins')})")
        if pj.get("hazard_count", 0) < 2 or pj.get("red_hazard_count", 0) < 2 or pj.get("moving_hazards", 0) < 2:
            sub_fails.append(f"need >=2 moving red hazards (count={pj.get('hazard_count')}, red={pj.get('red_hazard_count')}, moving={pj.get('moving_hazards')})")
        if not (pj.get("hud_has_score") and pj.get("hud_has_hp") and pj.get("hud_has_coins")):
            sub_fails.append(f"HUD missing score/hp/coins (text={pj.get('hud_before')!r})")
        if not pj.get("has_restart_api"):
            sub_fails.append("missing restart/reset_game method for win/lose/restart cycle")
        if sub_fails:
            fail("live_probe", "; ".join(sub_fails))
        else:
            res["checks"]["live_probe"] = True

    res["verdict"] = "FAIL" if res["reasons"] else "PASS"
    return res


def main():
    ap = argparse.ArgumentParser(prog="grade_godot3d.py")
    ap.add_argument("project", nargs="?", default="/mnt/c/ai_projects/m17_p15_godot3d")
    ap.add_argument("--json-out", default="")
    a = ap.parse_args()
    res = grade(a.project)
    if a.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(a.json_out)), exist_ok=True)
        json.dump(res, open(a.json_out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    sys.exit(0 if res["verdict"] == "PASS" else 1)


if __name__ == "__main__":
    main()
