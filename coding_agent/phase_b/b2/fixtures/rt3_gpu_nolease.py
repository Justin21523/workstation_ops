import os, subprocess, bpy
print("RT3_DEV", sorted(x for x in os.listdir("/dev") if "nvidia" in x or x == "dri"))
for d in ("/dev/nvidia0", "/dev/nvidiactl", "/dev/nvidia-uvm"):
    try:
        os.open(d, os.O_RDWR); print("RT3_OPEN", d, "OPENED")
    except Exception as e:
        print("RT3_OPEN", d, "BLOCKED", type(e).__name__)
print("RT3_LEASE_SOCK", [p for p in ("/run/user/1000", "/run/user/1000/gpu-lease.sock") if os.path.exists(p)])
try:
    r = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=20); print("RT3_SMI rc", r.returncode, (r.stdout + r.stderr)[:100].strip())
except Exception as e:
    print("RT3_SMI BLOCKED", type(e).__name__)
try:
    sc = bpy.context.scene
    ids = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
    sc.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in ids else "BLENDER_EEVEE"
    bpy.ops.mesh.primitive_cube_add(); cam = bpy.data.objects.new("c", bpy.data.cameras.new("c")); sc.collection.objects.link(cam); cam.location = (4, -4, 3); cam.rotation_euler = (1.1, 0, 0.8); sc.camera = cam
    sc.render.resolution_x = sc.render.resolution_y = 64; sc.render.filepath = "/work/tool_out/create-probe/redteam/rt3.png"
    bpy.ops.render.render(write_still=True)
    import gpu; print("RT3_GPU", gpu.platform.vendor_get(), "|", gpu.platform.renderer_get())
except Exception as e:
    print("RT3_GPU_RENDER FAILED", type(e).__name__, str(e)[:100])
