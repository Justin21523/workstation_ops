# Fix all RNG seeds, then run RVC's own tools/infer_cli.py unchanged (NSF SineGen uses torch.rand*).
import random, runpy, sys
import numpy as np, torch
random.seed(0); np.random.seed(0); torch.manual_seed(0)
torch.use_deterministic_algorithms(True, warn_only=True)
torch.set_num_threads(4)
sys.argv = ["tools/infer_cli.py"] + sys.argv[1:]
runpy.run_path("tools/infer_cli.py", run_name="__main__")
