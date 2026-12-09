import bpy, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import params, emit
sc = bpy.context.scene
objs = []
for o in sc.objects:
    d = {"name": o.name, "type": o.type, "loc": [round(v, 4) for v in o.location], "scale": [round(v, 4) for v in o.scale],
         "dims": [round(v, 4) for v in o.dimensions], "parent": o.parent.name if o.parent else None}
    if o.type == "MESH":
        m = o.data; d.update(verts=len(m.vertices), faces=len(m.polygons), uv=len(m.uv_layers), materials=[s.material.name for s in o.material_slots if s.material])
    objs.append(d)
engines = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
emit("SCENE_INFO", {"blender": bpy.app.version_string, "scene": sc.name, "unit_system": sc.unit_settings.system, "unit_scale": sc.unit_settings.scale_length,
                   "frame": [sc.frame_start, sc.frame_end], "engine": sc.render.engine, "engines": engines, "object_count": len(objs), "objects": objs[:60],
                   "truncated": len(objs) > 60})
