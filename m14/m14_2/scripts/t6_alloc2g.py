#!/usr/bin/env python
"""T6/T7 payload: allocate ~2 GiB on the 5080 via torch, hold SECONDS (argv[1], default 20), exit. Logs wall-clock times."""
import sys, time, torch
s = float(sys.argv[1]) if len(sys.argv) > 1 else 20
t0 = time.time()
x = torch.empty(2 * 1024**3, dtype=torch.uint8, device="cuda"); x.fill_(1); torch.cuda.synchronize()
print(f"ALLOC_DONE {time.time():.3f} alloc_s={time.time()-t0:.2f} reserved_MiB={torch.cuda.memory_reserved()/2**20:.0f}", flush=True)
try:
    time.sleep(s)
except BaseException as e:
    print(f"INTERRUPTED {time.time():.3f} {type(e).__name__}", flush=True); raise
print(f"EXIT_NORMAL {time.time():.3f}", flush=True)
