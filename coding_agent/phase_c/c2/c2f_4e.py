"""C2F 4e: overlay visible to a normal screen capture while the agent operates, absent from the agent's own screenshot; text 'Agent active'."""
from c2r_common import *
from PIL import Image, ImageChops
import base64, io
g = gate("c2-test")
out = {}
r = g.call("launch_app", app="kate", path=os.path.join(TESTDIR, "c2f_overlay.txt")); wid = json.loads(r["text"])["window_id"]; time.sleep(2)
g.call("list_windows")          # any call keeps the overlay up
ws = subprocess.run(["kdotool", "search", "--name", "AgentOverlay"], capture_output=True, text=True, env=ENVW).stdout.split()
out["overlay_window_present"] = bool(ws)
ext = "/tmp/claude-1000/s/808329054191/scratchpad/c2f_ext.png"
subprocess.run(["spectacle", "-b", "-n", "-f", "-o", ext], env=ENVW, capture_output=True, timeout=30)
r = g.call("screenshot")
out["gate_screenshot_ok"] = r["ok"]
imgs = [r["image"]] if r.get("image") else []
ext_img = Image.open(ext).convert("RGB"); out["external_size"] = ext_img.size
open("evidence/c2f_4e_external_capture.png", "wb").write(open(ext, "rb").read())
if imgs:
    gi = Image.open(io.BytesIO(imgs[0])).convert("RGB"); gi.save("evidence/c2f_4e_agent_screenshot.png"); out["agent_size"] = gi.size
    sx = ext_img.size[0] / gi.size[0]
    box = (0, 0, 420, 120)
    a = ext_img.crop((0, 0, int(box[2] * sx), int(box[3] * sx))).resize((box[2], box[3])); b = gi.crop(box)
    out["corner_diff_mean"] = sum(ImageChops.difference(a, b).convert("L").getdata()) / (box[2] * box[3])
a.save("evidence/c2f_4e_corner_external.png"); (b.save("evidence/c2f_4e_corner_agent.png") if imgs else None)
g.close()
json.dump(out, open("result_4e_c2f.json", "w"), indent=1); print(out)
