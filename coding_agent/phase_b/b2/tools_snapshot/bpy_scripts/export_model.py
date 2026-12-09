# Export the scene to glb/fbx, then re-import the result into an empty scene to prove it loads. Runs in the sandbox (no GPU).
import bpy, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import params, emit
P = params(); fmt = P["format"]; path = P["outfile"]
os.makedirs(os.path.dirname(path), exist_ok=True)
if fmt == "glb": bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=False)
else: bpy.ops.export_scene.fbx(filepath=path, use_selection=False)
size = os.path.getsize(path)
bpy.ops.wm.read_factory_settings(use_empty=True)
if fmt == "glb": bpy.ops.import_scene.gltf(filepath=path)
else: bpy.ops.import_scene.fbx(filepath=path)
ms = [o for o in bpy.context.scene.objects if o.type == "MESH"]
emit("EXPORT_RESULT", {"format": fmt, "file": path, "bytes": size, "reimport_ok": bool(ms), "reimport_meshes": len(ms),
                      "reimport_verts": sum(len(o.data.vertices) for o in ms), "reimport_faces": sum(len(o.data.polygons) for o in ms)})
