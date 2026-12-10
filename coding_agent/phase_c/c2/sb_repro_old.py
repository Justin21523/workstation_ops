"""C2F 1e-1: OLD realclip, SIGKILL during paste, x10, in the private sandbox. Records what Klipper does."""
import random
from sb_common import *
res = []
for n in range(10):
    reset(f"orig-{n}")
    time.sleep(0.5)
    h0 = hist(); c0 = clip_all()
    r, w = os.pipe()
    p = subprocess.Popen([OLD, "paste"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=ENV, pass_fds=(r,), preexec_fn=lambda: os.dup2(r, 3))
    p.stdin.write("測試文字 paste".encode()); p.stdin.close()
    assert p.stdout.readline().strip() == b"READY"
    time.sleep(random.uniform(0.05, 0.6))
    mid = types(); midhash = clip_all()
    p.kill(); p.wait(); os.close(w); os.close(r)
    time.sleep(1.5)
    h1 = hist(); c1 = clip_all()
    res.append({"n": n, "klipper_same": h0 == h1, "added": [x for x in h1 if x not in h0][:3], "hist_len": (len(h0), len(h1)), "top": h1[:2],
                "sel_types_after": types(), "clip_restored": c0 == c1})
    print(json.dumps(res[-1], ensure_ascii=False), flush=True)
json.dump(res, open("result_1e_old.json", "w"), ensure_ascii=False, indent=1)
print("changed", sum(1 for x in res if not x["klipper_same"]), "/10; clip restored", sum(1 for x in res if x["clip_restored"]), "/10")
