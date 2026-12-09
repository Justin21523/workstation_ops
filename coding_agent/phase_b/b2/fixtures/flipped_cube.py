import bpy, bmesh
bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0)
bmesh.ops.reverse_faces(bm, faces=bm.faces[:])   # every normal points inward
me = bpy.data.meshes.new("flipped"); bm.to_mesh(me); bm.free()
me.uv_layers.new(name="UVMap")
o = bpy.data.objects.new("flipped", me); bpy.context.scene.collection.objects.link(o)
