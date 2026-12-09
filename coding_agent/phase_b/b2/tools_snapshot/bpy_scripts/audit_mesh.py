# Six-dimension mesh audit (runs inside the sandbox, no GPU). Error items block (verdict FAIL); Warning items are reported only.
import bpy, bmesh, sys, os, math
from mathutils import kdtree
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import params, emit
P = params(); MAXF = int(P.get("max_faces", 20000)); ONLY = P.get("object")
items = []   # {dim, level, object, msg, value}
def add(dim, level, obj, msg, value=None): items.append({"dim": dim, "level": level, "object": obj, "msg": msg, "value": value})
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH" and (not ONLY or o.name == ONLY)]
if not meshes: add("scope", "Error", None, "no mesh objects to audit")
stats = {}
for o in meshes:
    me = o.data; bm = bmesh.new(); bm.from_mesh(me); bm.verts.ensure_lookup_table(); bm.edges.ensure_lookup_table(); bm.faces.ensure_lookup_table()
    nv, ne, nf = len(bm.verts), len(bm.edges), len(bm.faces); stats[o.name] = {"verts": nv, "edges": ne, "faces": nf}
    # 1 topology: non-manifold + isolated elements
    loose_v = [v.index for v in bm.verts if not v.link_edges]
    loose_e = [e.index for e in bm.edges if not e.link_faces]
    boundary = [e.index for e in bm.edges if len(e.link_faces) == 1]
    nonman = [e.index for e in bm.edges if len(e.link_faces) > 2]
    if loose_v: add("topology", "Error", o.name, "isolated vertices", len(loose_v))
    if loose_e: add("topology", "Error", o.name, "loose edges (no face)", len(loose_e))
    if nonman: add("topology", "Error", o.name, "non-manifold edges (>2 faces)", len(nonman))
    if boundary: add("topology", "Error", o.name, "boundary edges (open mesh)", len(boundary))
    closed = not (loose_v or loose_e or nonman or boundary)
    # 2 normals: signed volume per connected face island (closed meshes only); negative => inward normals
    if closed and nf:
        mw = o.matrix_world; flip = -1.0 if mw.determinant() < 0 else 1.0
        seen = set(); bad_islands = 0; islands = 0
        for f0 in bm.faces:
            if f0.index in seen: continue
            islands += 1; stack = [f0]; seen.add(f0.index); vol = 0.0
            while stack:
                f = stack.pop()
                vs = [mw @ v.co for v in f.verts]
                for i in range(1, len(vs) - 1): vol += vs[0].dot(vs[i].cross(vs[i + 1])) / 6.0
                for e in f.edges:
                    for g in e.link_faces:
                        if g.index not in seen: seen.add(g.index); stack.append(g)
            if vol * flip < 0: bad_islands += 1
        stats[o.name]["islands"] = islands
        if bad_islands: add("normals", "Error", o.name, "islands with negative signed volume (normals point inward)", bad_islands)
    elif nf:
        add("normals", "Warning", o.name, "signed-volume normal check skipped: mesh not closed")
    # 3 duplicate vertices (KDTree, 1e-5)
    kd = kdtree.KDTree(nv)
    for v in bm.verts: kd.insert(v.co, v.index)
    kd.balance(); dup = 0
    for v in bm.verts:
        dup += sum(1 for (_, i, _) in kd.find_range(v.co, 1e-5) if i > v.index)
    if dup: add("duplicates", "Error", o.name, "duplicate vertices within 1e-5", dup)
    # 4 mesh.validate on a copy (True = invalid data found)
    tmp = me.copy()
    try:
        if tmp.validate(verbose=False): add("validate", "Error", o.name, "mesh.validate() reported invalid data")
    finally:
        bpy.data.meshes.remove(tmp)
    # 5 face budget / n-gons / degenerate faces
    if nf > MAXF: add("faces", "Error", o.name, f"face count over limit {MAXF}", nf)
    ngon = sum(1 for f in bm.faces if len(f.verts) > 4); tri_ng = sum(1 for f in bm.faces if len(f.verts) > 4)
    if ngon: add("faces", "Warning", o.name, "n-gons (>4 verts)", ngon)
    degen = sum(1 for f in bm.faces if f.calc_area() < 1e-9)
    if degen: add("faces", "Error", o.name, "degenerate faces (area < 1e-9)", degen)
    # 6 scale + UV
    if any(abs(s - 1.0) > 1e-4 for s in o.scale): add("scale_uv", "Warning", o.name, "object scale not applied", [round(s, 4) for s in o.scale])
    dm = max(o.dimensions) if len(o.dimensions) else 0
    if dm < 1e-4 or dm > 1e3: add("scale_uv", "Error", o.name, "dimensions out of range (1e-4..1e3 m)", round(dm, 6))
    if len(me.uv_layers) == 0: add("scale_uv", "Warning", o.name, "no UV map")
    bm.free()
errors = [i for i in items if i["level"] == "Error"]
emit("AUDIT_JSON", {"verdict": "FAIL" if errors else "PASS", "errors": len(errors), "warnings": len(items) - len(errors), "max_faces": MAXF,
                   "objects": stats, "items": items})
