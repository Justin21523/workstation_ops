import json, subprocess, sys, time, io, re, base64
sys.path.insert(0, "/mnt/c/ai_tools/mcp-desktop")
import coordmap
from PIL import Image
p = subprocess.Popen(["/usr/bin/python3", "/mnt/c/ai_tools/mcp-desktop/desktop_mcp", "--client", "d2proxy"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
n = [0]
def rpc(m, params=None, notify=False):
    msg = {"jsonrpc": "2.0", "method": m, "params": params or {}}
    if not notify: n[0] += 1; msg["id"] = n[0]
    p.stdin.write(json.dumps(msg) + "\n"); p.stdin.flush()
    if notify: return
    while True:
        l = json.loads(p.stdout.readline())
        if l.get("id") == n[0]: return l
def call(tool, **a):
    r = rpc("tools/call", {"name": tool, "arguments": a}).get("result") or {}
    return "\n".join(c.get("text", "") for c in r["content"] if c["type"] == "text"), [base64.b64decode(c["data"]) for c in r["content"] if c["type"] == "image"], r.get("isError")
rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}); rpc("notifications/initialized", notify=True)
tools = {t["name"]: t for t in rpc("tools/list")["result"]["tools"]}
print("mouse_click schema props:", sorted(tools["mouse_click"]["inputSchema"]["properties"]), "required:", tools["mouse_click"]["inputSchema"].get("required"))
t, _, e = call("session_start", app_command="kate"); print("start", e)
time.sleep(5)
t, imgs, e = call("screenshot", max_edge=1000); im = Image.open(io.BytesIO(imgs[0])); print("downscaled shot", im.size)
t, _, e = call("find_ui_elements", query="File"); print(t[:400])
m = re.search(r"File[^\n]*?\[?(?:bounds|rect|geometry)?[^\d-]*(-?\d+)[, x]+(-?\d+)[, x]+(\d+)[, x]+(\d+)", t)
print("parsed bbox:", m.groups() if m else None)
if m:
    x, y, w, h = map(int, m.groups()); cx, cy = x + w / 2, y + h / 2
    sp = coordmap.parse_space_line(call("screenshot", max_edge=1000)[0], *im.size)
    ix, iy = coordmap.logical_to_image(cx, cy, sp)
    t, _, e = call("mouse_click", image_x=ix, image_y=iy); print("click via image coords:", (round(ix, 2), round(iy, 2)), "-> logical", coordmap.to_int_click(*coordmap.image_to_logical(ix, iy, sp)), "target", (cx, cy), "err", e, t[:120])
    time.sleep(1)
    t, _, e = call("find_ui_elements", query="Open"); print("menu opened?", "Open" in t, t[:200].replace("\n", " | "))
    t, _, e = call("mouse_click", image_x=ix, image_y=iy, x=5); print("both given ->", e, t[:100])
call("session_stop"); p.terminate()
