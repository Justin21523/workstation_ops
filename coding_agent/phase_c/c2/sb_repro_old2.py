"""C2F 1e-1b: OLD realclip, SIGKILL at a random moment from spawn (0..120 ms) -> hit the window right around set_selection."""
import random
from sb_common import *
res = []; N = int(sys.argv[1]) if len(sys.argv) > 1 else 40
BIN = sys.argv[2] if len(sys.argv) > 2 else OLD
for n in range(N):
    reset(f"orig-{n}"); time.sleep(0.4)
    h0 = hist()
    r, w = os.pipe()
    d = random.uniform(float(os.environ.get("LO", 0)), float(os.environ.get("HI", 0.12)))
    p = subprocess.Popen([BIN, "paste"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=ENV, pass_fds=(r,), preexec_fn=lambda: os.dup2(r, 3))
    p.stdin.write("測試文字 paste".encode()); p.stdin.close()
    time.sleep(d); p.kill(); p.wait(); os.close(w); os.close(r)
    time.sleep(1.2)
    h1 = hist()
    res.append({"n": n, "delay_ms": round(d * 1000), "same": h0 == h1, "added": [x for x in h1 if x not in h0][:2], "len": (len(h0), len(h1))})
    if h0 != h1: print(json.dumps(res[-1], ensure_ascii=False), flush=True)
json.dump(res, open("result_1e_old2_" + os.environ.get("TAG","a") + ".json", "w"), ensure_ascii=False, indent=1)
print("changed", sum(1 for x in res if not x["same"]), "/", N)
