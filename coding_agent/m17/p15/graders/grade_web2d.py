#!/usr/bin/env python3
"""Host-side immutable grader for M17 P1-5 Task B (Multi-module 2D Canvas ES Module game).

Verifies:
1. ES module split (engine.js, renderer.js, input.js, main.js) + index.html <canvas> + <script type="module">.
2. engine.js purity (tick(dt), seedable PRNG, NO requestAnimationFrame / Math.random / DOM coupling).
3. Determinism via Node.js import of engine.js.
4. Agent unit tests pass.
5. Host-side headless Playwright E2E against 127.0.0.1 server:
   - 0 console/page errors
   - read-only window.__GAME_STATE__
   - live keyboard input moves player & updates game state
   - non-blank canvas rendering, enemies/obstacles, score/level/hp, game-over/restart support.
"""
import argparse
import functools
import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import threading
import time
from playwright.sync_api import sync_playwright

FORBIDDEN_IN_ENGINE = [
    (r"\brequestAnimationFrame\b", "requestAnimationFrame"),
    (r"\bcancelAnimationFrame\b", "cancelAnimationFrame"),
    (r"\bMath\.random\b", "Math.random"),
    (r"\bdocument\.", "document DOM access"),
    (r"\bwindow\.", "window global access"),
]


def find_file(proj, name):
    for cand in (os.path.join(proj, name), os.path.join(proj, "src", name), os.path.join(proj, "js", name)):
        if os.path.isfile(cand):
            return cand
    for d, dn, fn in os.walk(proj):
        dn[:] = [x for x in dn if x not in (".git", "node_modules", "tests")]
        if name in fn:
            return os.path.join(d, name)
    return None


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def start_server(proj):
    handler = functools.partial(QuietHandler, directory=proj)
    srv = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


def run_agent_unit_tests(proj):
    pkg = os.path.join(proj, "package.json")
    if os.path.isfile(pkg):
        try:
            pj = json.load(open(pkg))
            if "test" in (pj.get("scripts") or {}):
                r = subprocess.run(["npm", "test", "--silent"], cwd=proj, capture_output=True, text=True, timeout=60)
                if r.returncode == 0:
                    return True, (r.stdout + r.stderr)[-500:]
        except Exception:
            pass
    tdir = os.path.join(proj, "tests")
    test_files = []
    if os.path.isdir(tdir):
        for f in sorted(os.listdir(tdir)):
            if re.search(r"(test_.*|.*\.test)\.(mjs|js)$", f):
                test_files.append(os.path.join(tdir, f))
    if not test_files:
        return False, "no unit test files found under tests/ (*.test.mjs / test_*.mjs)"
    r = subprocess.run(["node", "--test", *test_files], cwd=proj, capture_output=True, text=True, timeout=60)
    return r.returncode == 0, (r.stdout + "\n" + r.stderr)[-600:]


def check_engine_determinism(engine_path):
    script = r"""
import { pathToFileURL } from 'node:url';
const mod = await import(pathToFileURL(process.argv[1]).href);
const create = mod.createGame || mod.createState || mod.initGame || mod.createEngine;
const tick = mod.tick || mod.step;
if (typeof tick !== 'function') {
  console.error('engine.js must export tick(state, dt, input)');
  process.exit(2);
}
if (typeof create === 'function') {
  const s1 = create({ seed: 12345 });
  const s2 = create({ seed: 12345 });
  const s3 = create({ seed: 99999 });
  for (let i = 0; i < 60; i++) {
    tick(s1, 1/60, { right: true });
    tick(s2, 1/60, { right: true });
    tick(s3, 1/60, { right: true });
  }
  const j1 = JSON.stringify(s1), j2 = JSON.stringify(s2), j3 = JSON.stringify(s3);
  if (j1 !== j2) { console.error('non-deterministic with same seed'); process.exit(3); }
  if (j1 === j3) { console.error('seed had no effect across 12345 vs 99999'); process.exit(4); }
}
console.log(JSON.stringify({ ok: true, exports: Object.keys(mod) }));
"""
    r = subprocess.run(["node", "--input-type=module", "-e", script, engine_path], capture_output=True, text=True, timeout=20)
    return r.returncode == 0, (r.stdout + "\n" + r.stderr).strip()


def run_host_playwright(proj):
    srv, port = start_server(proj)
    url = f"http://127.0.0.1:{port}/index.html"
    console_errs = []
    page_errs = []
    info = {}
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path="/snap/bin/chromium", args=["--no-sandbox"])
            ctx = b.new_context(viewport={"width": 1280, "height": 800})
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: page_errs.append(str(e)))
            pg.on("console", lambda m: console_errs.append(m.text) if m.type == "error" else None)
            pg.goto(url, wait_until="networkidle", timeout=20000)
            pg.wait_for_timeout(500)

            canvas_box = pg.evaluate("""() => {
                const c = document.querySelector('canvas');
                if (!c) return null;
                const r = c.getBoundingClientRect();
                const ctx = c.getContext('2d');
                let nonZero = 0;
                if (ctx && c.width > 0 && c.height > 0) {
                    const d = ctx.getImageData(0, 0, Math.min(c.width, 160), Math.min(c.height, 90)).data;
                    const first = [d[0], d[1], d[2]];
                    for (let i = 0; i < d.length; i += 4) {
                        if (d[i] !== first[0] || d[i+1] !== first[1] || d[i+2] !== first[2]) { nonZero++; }
                    }
                }
                return { w: r.width, h: r.height, cw: c.width, ch: c.height, distinctPixels: nonZero };
            }""")
            info["canvas"] = canvas_box

            state_check = pg.evaluate("""() => {
                const s = window.__GAME_STATE__;
                if (!s || typeof s !== 'object') return { exists: false };
                const beforeScore = s.score;
                let frozen = Object.isFrozen(s);
                try { s.score = 999999; } catch (e) {}
                const mutated = window.__GAME_STATE__.score !== beforeScore;
                return { exists: true, frozen, readOnly: !mutated, keys: Object.keys(s), snapshot: s };
            }""")
            info["initial_state"] = state_check

            # Simulate real keyboard movement
            pg.keyboard.down("ArrowRight")
            pg.wait_for_timeout(450)
            pg.keyboard.up("ArrowRight")
            pg.keyboard.down("KeyD")
            pg.wait_for_timeout(350)
            pg.keyboard.up("KeyD")
            pg.keyboard.down("ArrowDown")
            pg.wait_for_timeout(300)
            pg.keyboard.up("ArrowDown")
            pg.keyboard.press("Space")
            pg.wait_for_timeout(400)

            s_after = pg.evaluate("() => window.__GAME_STATE__")
            info["after_move_state"] = s_after

            # Test restart key / button if present
            pg.keyboard.press("KeyR")
            pg.wait_for_timeout(200)
            s_restart = pg.evaluate("() => window.__GAME_STATE__")
            info["after_restart_state"] = s_restart

            ctx.close()
            b.close()
    finally:
        srv.shutdown()
    info["console_errors"] = console_errs
    info["page_errors"] = page_errs
    return info


def grade(proj):
    proj = os.path.realpath(proj)
    res = {"project": proj, "checks": {}, "details": {}, "reasons": []}

    def fail(k, msg):
        res["checks"][k] = False
        res["reasons"].append(f"{k}: {msg}")

    # 1. Structure & ES modules
    idx = find_file(proj, "index.html")
    eng = find_file(proj, "engine.js")
    ren = find_file(proj, "renderer.js")
    inp = find_file(proj, "input.js")
    main_js = find_file(proj, "main.js")
    missing = [n for n, p in [("index.html", idx), ("engine.js", eng), ("renderer.js", ren), ("input.js", inp), ("main.js", main_js)] if not p]
    if missing:
        fail("structure", f"missing required module/file(s): {missing}")
        res["verdict"] = "FAIL"
        return res
    html_txt = open(idx, errors="replace").read()
    if "<canvas" not in html_txt.lower() or 'type="module"' not in html_txt.lower():
        fail("structure", "index.html missing <canvas> or <script type='module'>")
    else:
        res["checks"]["structure"] = True

    # 2. engine.js purity & exports
    eng_txt = open(eng, errors="replace").read()
    violations = [desc for pat, desc in FORBIDDEN_IN_ENGINE if re.search(pat, eng_txt)]
    has_tick = bool(re.search(r"\bexport\s+(?:function|const)\s+tick\b|\btick\s*\(", eng_txt))
    has_seed = bool(re.search(r"seed|rng|prng|mulberry", eng_txt, re.I))
    if violations or not has_tick or not has_seed:
        fail("engine_purity", f"violations={violations} has_tick={has_tick} has_seed={has_seed}")
    else:
        det_ok, det_out = check_engine_determinism(eng)
        res["details"]["determinism"] = det_out
        if not det_ok:
            fail("engine_purity", f"determinism check failed: {det_out}")
        else:
            res["checks"]["engine_purity"] = True

    # 3. Unit tests
    ut_ok, ut_out = run_agent_unit_tests(proj)
    res["details"]["unit_tests"] = ut_out
    if not ut_ok:
        fail("unit_tests", ut_out[-300:])
    else:
        res["checks"]["unit_tests"] = True

    # 4. Playwright E2E
    pw = run_host_playwright(proj)
    res["details"]["playwright"] = pw
    if pw["console_errors"] or pw["page_errors"]:
        fail("playwright_errors", f"console={pw['console_errors'][:3]} page={pw['page_errors'][:3]}")
    else:
        res["checks"]["playwright_errors"] = True

    cv = pw.get("canvas") or {}
    if not cv or cv.get("w", 0) < 200 or cv.get("h", 0) < 150 or cv.get("distinctPixels", 0) < 5:
        fail("canvas_render", f"invalid/blank canvas: {cv}")
    else:
        res["checks"]["canvas_render"] = True

    st0 = pw.get("initial_state") or {}
    if not st0.get("exists") or not st0.get("readOnly"):
        fail("game_state_readonly", f"window.__GAME_STATE__ missing or mutable: {st0}")
    else:
        res["checks"]["game_state_readonly"] = True

    s0 = st0.get("snapshot") or {}
    s1 = pw.get("after_move_state") or {}
    p0 = s0.get("player") or {}
    p1 = s1.get("player") or {}
    moved = (p0.get("x") != p1.get("x")) or (p0.get("y") != p1.get("y"))
    has_entities = isinstance(s0.get("enemies") or s0.get("obstacles"), list) and len(s0.get("enemies") or s0.get("obstacles") or []) >= 1
    has_fields = all(k in s0 for k in ("score", "level")) and any(k in s0 for k in ("hp", "health", "lives")) and any(k in s0 for k in ("status", "state", "gameOver"))
    if not moved or not has_entities or not has_fields:
        fail("gameplay_e2e", f"moved={moved} has_entities={has_entities} has_fields={has_fields} p0={p0} p1={p1}")
    else:
        res["checks"]["gameplay_e2e"] = True

    res["verdict"] = "FAIL" if res["reasons"] else "PASS"
    return res


def main():
    ap = argparse.ArgumentParser(prog="grade_web2d.py")
    ap.add_argument("project", nargs="?", default="/mnt/c/ai_projects/m17_p15_web2d")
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
