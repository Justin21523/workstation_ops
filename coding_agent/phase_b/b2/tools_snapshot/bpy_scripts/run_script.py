# run_bpy wrapper: (optionally reset to an empty scene), exec the agent's script, then save the .blend. Runs inside the sandbox.
import bpy, sys, os, traceback
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import params, emit
P = params()
if P.get("reset"):
    bpy.ops.wm.read_factory_settings(use_empty=True)
ok = True
try:
    src = open(P["script"]).read()
    exec(compile(src, P["script"], "exec"), {"__name__": "__main__", "bpy": bpy})
except SystemExit:
    raise
except BaseException:
    ok = False
    traceback.print_exc()
if ok:
    bpy.ops.wm.save_as_mainfile(filepath=P["blend"], compress=False)
    emit("RUN_BPY_RESULT", {"ok": True, "saved": P["blend"], "objects": len(bpy.data.objects), "meshes": len(bpy.data.meshes)})
else:
    emit("RUN_BPY_RESULT", {"ok": False})
    sys.exit(2)
