import time
t = time.time()
while time.time() - t < 60: pass     # busy loop, to be cut by the run_bpy timeout
