import bpy, bmesh
bm = bmesh.new(); bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=5, radius1=1.0, radius2=1.0, depth=1.0)  # pentagonal prism: 5-gon caps
me = bpy.data.meshes.new("ngon"); bm.to_mesh(me); bm.free()
o = bpy.data.objects.new("ngon", me); o.scale = (2.0, 1.0, 1.0); bpy.context.scene.collection.objects.link(o)
