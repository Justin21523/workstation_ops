"""C2F 1e: the selection OWNER dies while realclip snapshots it (the incident mechanism). Usage: N BIN"""
import random, select
from sb_common import *
N = int(sys.argv[1]); BIN = sys.argv[2]; res = []
open(SB + "/hold.txt", "w").write("holder text 持有者")
for n in range(N):
    reset(f"orig-{n}"); time.sleep(0.4)
    h0 = hist()
    hold = subprocess.Popen([NEW, "hold", f"text/plain;charset=utf-8={SB}/hold.txt", f"text/plain={SB}/hold.txt"], stdout=subprocess.PIPE, env=ENV, text=True)
    hold.stdout.readline(); time.sleep(0.3)
    p, w = spawn_paste(BIN)
    time.sleep(random.uniform(0.0, 0.12)); hold.kill()
    l1 = rl(p).strip(); os.write(w, b"DONE\n"); os.close(w); l2 = rl(p).strip()
    time.sleep(1.2)
    h1 = hist(); pend = glob.glob(ENV["REALCLIP_STATE"] + "/*")
    res.append({"n": n, "same": h0 == h1, "added": [x for x in h1 if x not in h0][:2], "restored": l2.decode(), "pending_left": len(pend), "types": types()})
    if h0 != h1 or pend: print(json.dumps(res[-1], ensure_ascii=False), flush=True)
    p.kill(); p.wait()
print("changed", sum(1 for x in res if not x["same"]), "/", N, "pending_left", sum(x["pending_left"] for x in res))
json.dump(res, open(f"result_1e_owner_dies_{os.path.basename(BIN)}.json", "w"), ensure_ascii=False, indent=1)
