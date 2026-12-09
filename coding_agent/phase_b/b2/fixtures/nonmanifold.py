import bpy, bmesh
bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0)
bm.faces.ensure_lookup_table(); bm.faces.remove(bm.faces[0])      # open box: boundary edges
bm.verts.new((3.0, 3.0, 3.0))                                      # isolated vertex
me = bpy.data.meshes.new("nonman"); bm.to_mesh(me); bm.free()
o = bpy.data.objects.new("nonman", me); bpy.context.scene.collection.objects.link(o)
