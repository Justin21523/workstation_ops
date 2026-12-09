# bootstrap: Blender cannot open a .blend that does not exist yet, so the first call for a job saves an empty scene.
import bpy, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import params, emit
P = params()
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.save_as_mainfile(filepath=P["blend"], compress=False)
emit("INIT_RESULT", {"ok": True, "blend": P["blend"]})
