import bpy, bmesh
bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0)
bmesh.ops.create_cube(bm, size=1.0)               # second coincident cube: every vertex duplicated (not welded)
me = bpy.data.meshes.new("dups"); bm.to_mesh(me); bm.free(); me.uv_layers.new(name="UVMap")
o = bpy.data.objects.new("dups", me); bpy.context.scene.collection.objects.link(o)
me2 = bpy.data.meshes.new("degen")                  # a triangle with zero area (collinear)
me2.from_pydata([(0,0,0),(1,0,0),(2,0,0)], [], [(0,1,2)]); me2.update()
o2 = bpy.data.objects.new("degen", me2); o2.location = (5,0,0); bpy.context.scene.collection.objects.link(o2)
