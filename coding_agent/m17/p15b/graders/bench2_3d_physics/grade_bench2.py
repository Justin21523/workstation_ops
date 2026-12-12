#!/usr/bin/env python3
"""Host-immutable grader for Bench 2: 3D Spatial Geometry & Jump Physics."""
import argparse
import json
import math
import os
import shutil
import sys
import tempfile


def _purge_modules():
    for name in ("vec3", "quat", "aabb", "character"):
        sys.modules.pop(name, None)


def _approx(a: float, b: float, eps: float = 1e-4) -> bool:
    return abs(a - b) <= eps


def grade_repo(repo_dir: str) -> dict:
    failures = []
    checks = {}
    repo_dir = os.path.abspath(repo_dir)
    for req in ("vec3.py", "quat.py", "aabb.py", "character.py"):
        if not os.path.isfile(os.path.join(repo_dir, req)):
            failures.append(f"missing required module: {req}")
    if failures:
        return {"passed": False, "failures": failures, "checks": checks}

    _purge_modules()
    sys.path.insert(0, repo_dir)
    try:
        from vec3 import Vec3
        from quat import Quat
        from aabb import AABB
        from character import CharacterBody3D
    except Exception as ex:
        return {"passed": False, "failures": [f"import error: {ex}"], "checks": checks}
    finally:
        if sys.path and sys.path[0] == repo_dir:
            sys.path.pop(0)

    # 1. Right-handed Y+90 rotation: (1, 0, 0) rotated +pi/2 around Y -> (0, 0, -1)
    qy = Quat.from_axis_angle(Vec3(0, 1, 0), math.pi / 2.0)
    rv = qy.rotate_vec(Vec3(1, 0, 0))
    checks["rotate_y90"] = [round(rv.x, 5), round(rv.y, 5), round(rv.z, 5)]
    if not (_approx(rv.x, 0.0) and _approx(rv.y, 0.0) and _approx(rv.z, -1.0)):
        failures.append(f"Quat rotate_vec(+90deg Y) of (1,0,0) = {rv}, expected (0,0,-1)")

    # 2. YXZ Euler vs explicit qy * qx * qz and orthonormal matrix det=+1
    yaw, pitch, roll = 0.7, -0.4, 0.25
    qe = Quat.from_euler_yxz(yaw, pitch, roll)
    qref = (
        Quat.from_axis_angle(Vec3(0, 1, 0), yaw)
        * Quat.from_axis_angle(Vec3(1, 0, 0), pitch)
        * Quat.from_axis_angle(Vec3(0, 0, 1), roll)
    ).normalized()
    vtest = Vec3(1.2, -0.5, 2.3)
    ve = qe.rotate_vec(vtest)
    vr = qref.rotate_vec(vtest)
    if not (_approx(ve.x, vr.x) and _approx(ve.y, vr.y) and _approx(ve.z, vr.z)):
        failures.append(f"from_euler_yxz mismatch: rotated {ve} != {vr}")

    m = qe.to_mat3()
    det = (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )
    checks["mat3_det"] = round(det, 6)
    if not _approx(det, 1.0, 1e-4):
        failures.append(f"rotation matrix det={det}, expected +1.0")

    # 3. Quaternion double-cover shortest-path SLERP: slerp(q, -q, 0.5) must stay near +q (dot > 0.999)
    q1 = Quat.from_axis_angle(Vec3(0, 1, 0), 0.3)
    q2_neg = Quat(-q1.x, -q1.y, -q1.z, -q1.w)
    # Also test nearby orientation flipped across antipode: +20 deg vs antipodal +40 deg
    q_b = Quat.from_axis_angle(Vec3(0, 1, 0), 0.6)
    q_b_anti = Quat(-q_b.x, -q_b.y, -q_b.z, -q_b.w)
    mid = Quat.slerp(q1, q_b_anti, 0.5)
    vm = mid.rotate_vec(Vec3(0, 0, -1))
    expected_mid = Quat.from_axis_angle(Vec3(0, 1, 0), 0.45).rotate_vec(Vec3(0, 0, -1))
    checks["slerp_antipodal_dot"] = round(vm.dot(expected_mid), 5)
    if vm.dot(expected_mid) < 0.999:
        failures.append(f"SLERP took long antipodal path: rotated {vm} vs expected {expected_mid}")
    mid_same = Quat.slerp(q1, q2_neg, 0.5)
    if abs(mid_same.x * q1.x + mid_same.y * q1.y + mid_same.z * q1.z + mid_same.w * q1.w) < 0.999:
        failures.append("SLERP(q, -q, 0.5) failed identity shortest-path invariant")

    # 4. AABB Minimum Translation Vector push-out across axes
    obs = AABB(Vec3(0.0, 0.0, 0.0), Vec3(4.0, 4.0, 4.0))
    probe_left = AABB(Vec3(-0.6, 1.0, 1.0), Vec3(0.4, 2.0, 2.0))  # 0.4 overlap on -X face
    mtv_l = probe_left.minimum_translation_vector(obs)
    checks["aabb_mtv_left"] = [round(mtv_l.x, 4), round(mtv_l.y, 4), round(mtv_l.z, 4)]
    if not (_approx(mtv_l.x, -0.4) and _approx(mtv_l.y, 0.0) and _approx(mtv_l.z, 0.0)):
        failures.append(f"AABB left push-out MTV={mtv_l}, expected (-0.4, 0, 0)")

    probe_top = AABB(Vec3(1.5, 3.8, 1.5), Vec3(2.5, 4.8, 2.5))  # 0.2 overlap on +Y face
    mtv_t = probe_top.minimum_translation_vector(obs)
    checks["aabb_mtv_top"] = [round(mtv_t.x, 4), round(mtv_t.y, 4), round(mtv_t.z, 4)]
    if not (_approx(mtv_t.x, 0.0) and _approx(mtv_t.y, 0.2) and _approx(mtv_t.z, 0.0)):
        failures.append(f"AABB top push-out MTV={mtv_t}, expected (0, +0.2, 0)")

    # 5. Y-up parabolic jump arc, apex height, obstacle push-out, and landing clamp
    body = CharacterBody3D(pos=Vec3(0.0, 0.0, 0.0), gravity=20.0, jump_speed=8.0, on_ground=True)
    jumped = body.jump()
    if not jumped or body.vel.y <= 0.0:
        failures.append(f"jump() must set positive Y-up velocity, got jumped={jumped}, vel.y={body.vel.y}")
    max_y = 0.0
    dt = 1.0 / 60.0
    landed_step = None
    wall = [AABB(Vec3(1.2, 0.0, -2.0), Vec3(2.2, 3.0, 2.0))]
    for step_i in range(1, 90):
        body.step(Vec3(1.0, 0.0, 0.0), 4.0, dt, obstacles=wall, floor_y=0.0)
        if body.pos.y > max_y:
            max_y = body.pos.y
        if landed_step is None and body.on_ground and step_i > 5:
            landed_step = step_i
    # Analytic apex h = v^2 / (2g) = 64 / 40 = 1.6m (semi-implicit Euler ~1.53m)
    checks["jump_physics"] = {
        "max_y": round(max_y, 4),
        "landed_step": landed_step,
        "final_pos": [round(body.pos.x, 4), round(body.pos.y, 4), round(body.pos.z, 4)],
        "on_ground": body.on_ground,
    }
    if not (1.40 <= max_y <= 1.70):
        failures.append(f"jump apex max_y={max_y:.4f} outside expected [1.40, 1.70]m")
    if landed_step is None or not body.on_ground or not _approx(body.pos.y, 0.0):
        failures.append(f"character failed to land and clamp to floor_y=0: pos.y={body.pos.y}, on_ground={body.on_ground}")
    if body.pos.x > 1.2 - body.half_extents.x + 1e-3:
        failures.append(f"character penetrated wall AABB at x>=1.2: pos.x={body.pos.x:.4f}")

    return {"passed": len(failures) == 0, "failures": failures, "checks": checks}


def selftest() -> int:
    here = os.path.dirname(os.path.realpath(__file__))
    with tempfile.TemporaryDirectory(prefix="bench2_selftest_") as tmp:
        starter_dst = os.path.join(tmp, "starter")
        ref_dst = os.path.join(tmp, "reference")
        shutil.copytree(os.path.join(here, "starter"), starter_dst)
        shutil.copytree(os.path.join(here, "reference"), ref_dst)

        res_bad = grade_repo(starter_dst)
        res_good = grade_repo(ref_dst)
        out = {"bench": "bench2_3d_physics", "starter": res_bad, "reference": res_good}
        print(json.dumps(out, indent=2))
        ok = (not res_bad["passed"]) and res_good["passed"]
        return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(selftest())
    if not a.repo:
        ap.error("provide --repo or --selftest")
    res = grade_repo(a.repo)
    print(json.dumps(res, indent=2))
    sys.exit(0 if res["passed"] else 1)


if __name__ == "__main__":
    main()
