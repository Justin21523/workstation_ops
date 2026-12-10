"""C2F 1e-1c: chained pastes with a consumer (wl-paste) as in the real type_text loop; SIGKILL at a random moment of a random paste; then the next chain starts at once.
Usage: sb_repro_old3.py N BIN"""
import random
from sb_common import *
N = int(sys.argv[1]); BIN = sys.argv[2] if len(sys.argv) > 2 else OLD
res = []
def paste(kill_at=None):
    r, w = os.pipe()
    p = subprocess.Popen([BIN, "paste"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=ENV, pass_fds=(r,), preexec_fn=lambda: os.dup2(r, 3))
    p.stdin.write("第 N 行：連續打字測試。\n".encode()); p.stdin.close()
    t0 = time.time()
    if kill_at is not None:
        time.sleep(kill_at); p.kill(); p.wait(); os.close(w); os.close(r); return "killed"
    line = p.stdout.readline().strip()
    c = sh("wl-paste", "--no-newline", "-t", "text/plain;charset=utf-8") if line == b"READY" else None   # consumer = Kate pasting
    os.write(w, b"DONE\n"); os.close(w)
    l2 = p.stdout.readline().strip(); os.close(r)
    return line + b"/" + l2
reset("orig-start"); time.sleep(0.5)
for n in range(N):
    h0 = hist()
    k = random.randint(1, 3)
    for i in range(k): paste()
    paste(kill_at=random.uniform(0.05, 0.3))       # kill mid-paste
    paste()                                         # the next trial starts immediately
    time.sleep(1.2)
    h1 = hist()
    res.append({"n": n, "same": h0 == h1, "added": [x for x in h1 if x not in h0][:2], "len": (len(h0), len(h1))})
    print(json.dumps(res[-1], ensure_ascii=False), flush=True)
    reset(f"orig-{n}"); time.sleep(0.3)
print("changed", sum(1 for x in res if not x["same"]), "/", N)
