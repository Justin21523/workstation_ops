import bpy, bmesh
bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0)
me = bpy.data.meshes.new("good"); bm.to_mesh(me); bm.free()
me.uv_layers.new(name="UVMap")
o = bpy.data.objects.new("good", me); bpy.context.scene.collection.objects.link(o)
