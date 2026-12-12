#!/usr/bin/env python3
"""opencode_web_drive.py PROJECT PASSWORD FIXTURES OUTDIR -- plays the user in opencode web (real browser): opens the project, attaches the UI-error screenshot with the
paperclip, uploads the narrated screen recording on the media-drop page, sends the prompt, waits for the agent to finish.  Records a browser video + screenshots into OUTDIR."""
import base64, json, mimetypes, os, re, subprocess, sys, time, urllib.request
from playwright.sync_api import sync_playwright

proj, pw, fx, out = sys.argv[1:5]
port = os.environ.get("OPENCODE_WEB_PORT", "4097")
timeout_s = int(os.environ.get("DRIVE_TIMEOUT", "840"))
base = f"http://127.0.0.1:{port}"
enc = base64.urlsafe_b64encode(proj.encode()).decode().rstrip("=")
os.makedirs(out, exist_ok=True); FR = os.environ.get("DRIVE_FRAMES") or os.path.join(out, "frames"); os.makedirs(FR, exist_ok=True); nfr = [0]
PROMPT = os.environ.get("DRIVE_PROMPT") or ("The attached screenshot shows a bug in our checkout page, and I uploaded a screen recording of me explaining it: "
          ".media/inbox/screen_recording_with_voice.mp4 (it is already uploaded; use the media_prepare tool on it and listen to what I say). "
          "Fix the project in this directory so that everything the screenshot and the recording ask for works and all tests pass. "
          "Do not change the tests.")
drop_url = re.search(r"http://\S+", open(os.path.join(proj, ".media", "drop.log")).read()).group(0)
log = lambda *a: print("[drive]", *a, flush=True)
buf = lambda n: {"name": n, "mimeType": mimetypes.guess_type(n)[0] or "application/octet-stream", "buffer": open(os.path.join(fx, n), "rb").read()}

def snap(page):
    """Poor man's screen recording (Playwright's own video needs a downloaded ffmpeg): JPEG frames -> mp4 with the system ffmpeg at the end."""
    nfr[0] += 1; page.screenshot(path=f"{FR}/f_{nfr[0]:05d}.jpg", type="jpeg", quality=60)


def status():
    try:
        rq = urllib.request.Request(f"{base}/session/status?directory={proj}", headers={"Authorization": "Basic " + base64.b64encode(f"opencode:{pw}".encode()).decode()})
        return json.load(urllib.request.urlopen(rq, timeout=5))
    except Exception as ex:
        return {"_err": str(ex)}

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/snap/bin/chromium", args=["--no-sandbox"])
    ctx = b.new_context(http_credentials={"username": "opencode", "password": pw}, viewport={"width": 1400, "height": 900})
    drop = ctx.new_page(); drop.goto(drop_url); drop.wait_for_timeout(500)
    drop.set_input_files("#inp", [buf("screen_recording_with_voice.mp4")])
    for _ in range(120):
        snap(drop)
        t = drop.inner_text("#out")
        if "prepared:" in t or "failed" in t: break
        drop.wait_for_timeout(1000)
    log("media-drop:", drop.inner_text("#out").replace("\n", " | ")[:300]); drop.screenshot(path=f"{out}/01_media_drop.png")
    pg = ctx.new_page(); pg.goto(f"{base}/{enc}/session"); pg.wait_for_selector("[data-component=prompt-input]", timeout=60000); pg.wait_for_timeout(1500)
    pg.set_input_files("input[type=file]", [buf("cart_error_screenshot.png")]); pg.wait_for_timeout(1500)
    pg.screenshot(path=f"{out}/02_attached.png")
    pg.click("[data-component=prompt-input]"); pg.keyboard.type(PROMPT, delay=2); pg.wait_for_timeout(500)
    pg.screenshot(path=f"{out}/03_typed.png")
    pg.keyboard.press("Enter"); t0 = time.time(); log("prompt sent")
    seen_busy = False; last = {}
    while time.time() - t0 < timeout_s:
        pg.wait_for_timeout(1500); snap(pg); s = status(); last = s
        busy = any(isinstance(v, dict) and v.get("type") in ("busy", "retry") for v in s.values())
        seen_busy = seen_busy or busy
        if int(time.time() - t0) % 60 < 3: log(f"t={int(time.time()-t0)}s status={json.dumps(s)[:120]}")
        if seen_busy and not busy and time.time() - t0 > 20: break
    pg.wait_for_timeout(2500); pg.screenshot(path=f"{out}/04_done.png", full_page=False)
    txt = pg.inner_text("body"); open(f"{out}/final_page_text.txt", "w").write(txt)
    log("finished after %ds, seen_busy=%s last=%s" % (time.time() - t0, seen_busy, json.dumps(last)[:150]))
    ctx.close(); b.close()
subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", "2", "-i", f"{FR}/f_%05d.jpg", "-vf", "scale=1400:-2", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "veryfast", f"{out}/web_session_2fps.mp4"], check=False)
log("video:", f"{out}/web_session_2fps.mp4", f"({nfr[0]} frames @2fps)")
