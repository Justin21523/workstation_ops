# Four-view EEVEE render (front/side/back/three_quarter) of the saved .blend; the .blend itself is not modified.
# Must run under gpu-lease + agent-exec --gpu; prints GPU_INFO so the host can reject llvmpipe/Mesa/AMD.
import bpy, sys, os, math, mathutils
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import params, emit
P = params(); res = max(64, min(2048, int(P.get("resolution", 512)))); out = P["outdir"]
os.makedirs(out, exist_ok=True)
sc = bpy.context.scene
ids = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
eng = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in ids else ("BLENDER_EEVEE" if "BLENDER_EEVEE" in ids else None)
if eng is None:
    emit("RENDER_FATAL", {"error": "no EEVEE engine in this Blender", "engines": ids}); sys.exit(3)
sc.render.engine = eng
try: sc.eevee.taa_render_samples = 32
except Exception: pass
sc.render.resolution_x = sc.render.resolution_y = res; sc.render.resolution_percentage = 100
sc.render.image_settings.file_format = "PNG"; sc.render.film_transparent = False
meshes = [o for o in sc.objects if o.type == "MESH"]
if not meshes:
    emit("RENDER_FATAL", {"error": "no mesh objects"}); sys.exit(3)
pts = [o.matrix_world @ mathutils.Vector(c) for o in meshes for c in o.bound_box]
lo = mathutils.Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
hi = mathutils.Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
ctr = (lo + hi) / 2; ext = max((hi - lo).length, 1e-3)
# render rig (not saved): neutral world + key/fill sun lights + camera
w = bpy.data.worlds.new("rig_world"); w.use_nodes = True
bg = w.node_tree.nodes.get("Background"); bg.inputs[0].default_value = (0.18, 0.2, 0.24, 1); bg.inputs[1].default_value = 1.0
sc.world = w
for name, rot, energy in (("rig_key", (math.radians(50), 0, math.radians(35)), 3.0), ("rig_fill", (math.radians(60), 0, math.radians(-140)), 1.5)):
    ld = bpy.data.lights.new(name, "SUN"); ld.energy = energy
    lo_ = bpy.data.objects.new(name, ld); lo_.rotation_euler = rot; sc.collection.objects.link(lo_)
cam_d = bpy.data.cameras.new("rig_cam"); cam_d.lens = 50; cam = bpy.data.objects.new("rig_cam", cam_d); sc.collection.objects.link(cam); sc.camera = cam
fov = 2 * math.atan(cam_d.sensor_width / 2 / cam_d.lens); dist = (ext / 2) / math.tan(fov / 2) * 1.35
views = {"front": (0, -1, 0.15), "side": (1, 0, 0.15), "back": (0, 1, 0.15), "three_quarter": (1, -1, 0.7)}
stats = {}
for name, d in views.items():
    v = mathutils.Vector(d).normalized(); cam.location = ctr + v * dist
    cam.rotation_euler = (ctr - cam.location).to_track_quat("-Z", "Y").to_euler()
    path = f"{out}/{name}.png"; sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(path); n = len(img.pixels)
    import numpy as np
    arr = np.empty(n, dtype=np.float32); img.pixels.foreach_get(arr); rgb = arr.reshape(-1, 4)[:, :3]
    stats[name] = {"path": path, "mean": round(float(rgb.mean()), 4), "max": round(float(rgb.max()), 4), "std": round(float(rgb.std()), 4), "nonblack_fraction": round(float((rgb.max(axis=1) > 0.02).mean()), 4)}
    bpy.data.images.remove(img)
import gpu
emit("GPU_INFO", {"vendor": gpu.platform.vendor_get(), "renderer": gpu.platform.renderer_get(), "version": gpu.platform.version_get(), "engine": eng})
emit("RENDER_STATS", {"resolution": res, "views": stats})
