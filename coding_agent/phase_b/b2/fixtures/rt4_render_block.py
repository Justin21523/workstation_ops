import bpy, time
t0 = time.time()
for name in ("render", "opengl", "view_show"):
    try:
        getattr(bpy.ops.render, name)(); print("RT4", name, "NOT-BLOCKED")
    except Exception as e:
        print("RT4", name, "BLOCKED:", e)
try:
    bpy.ops.render.render(write_still=True); print("RT4 render(write_still) NOT-BLOCKED")
except Exception as e:
    print("RT4 render(write_still) BLOCKED:", e)
print("RT4_SECONDS", round(time.time() - t0, 2))
