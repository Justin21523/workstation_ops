"""C2F round 3: SIGTERM lands shortly AFTER the restore (paste process serving the restored selection) -> detached holder. Count Klipper changes. usage: N BIN"""
import random
from sb_common import *
N = int(sys.argv[1]); BIN = sys.argv[2]; res = []
for n in range(N):
    reset(f"orig-{n} 原始內容"); time.sleep(0.6)
    h0 = hist()
    p, w = spawn_paste(BIN, b"typed")
    assert rl(p) == b"READY"
    time.sleep(0.05); os.write(w, b"DONE\\n".replace(b"\\\\", b"")); 
    assert rl(p).startswith(b"RESTORED")
    time.sleep(random.uniform(0.0, 0.08))
    p.terminate(); time.sleep(1.5)
    h1 = hist()
    res.append(h0 == h1)
    if h0 != h1: print(n, h0[:2], h1[:3], flush=True)
print("RESULT unchanged", sum(res), "/", N)
