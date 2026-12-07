"""H3-3b renders through the formal H3 API. Resumable: evidence/renders.jsonl + evidence/state.json.
usage: run.py D1|D2|D3|D5|D6|D4 ..."""
import json, shutil, subprocess, sys, time
sys.path[:0] = ["/mnt/c/ai_projects/workstation_ops/h3_3b/scripts", "/mnt/c/ai_tools/ops/acceptance"]
import httpx
import h3_test_flag
import lab

W = lab.W
LOG, STATE = W / "evidence/renders.jsonl", W / "evidence/state.json"
CAP = 70
API = "/api/v1"
OUTPUT = "/mnt/c/ai_tools/comfyui/output"
SEEDS = [93001 + i for i in range(8)]
TWO = [("s2", "I saved this spot just for us."), ("s1", "You really waited here the whole afternoon?")]
api = httpx.Client(base_url="http://127.0.0.1:8000", timeout=600, trust_env=False)
state = json.loads(STATE.read_text()) if STATE.exists() else {}


def rows():
    return [json.loads(l) for l in LOG.read_text().splitlines()] if LOG.exists() else []


def save():
    STATE.write_text(json.dumps(state, indent=1))


def health(group):
    assert api.get(f"{API}/health").json()["status"] == "ok", "H3 health"
    httpx.get("http://127.0.0.1:8188/system_stats", timeout=30, trust_env=False).raise_for_status()
    mem = int(next(l for l in open("/proc/meminfo") if l.startswith("MemAvailable")).split()[1]) / 1048576
    oom = subprocess.run("journalctl -k --since '2026-12-04 10:00' --no-pager 2>/dev/null | grep -ciE 'out of memory|oom-kill'",
                         shell=True, capture_output=True, text=True).stdout.strip()
    print(f"[{group}] health ok, MemAvailable {mem:.1f} GiB, OOM {oom}", flush=True)
    assert mem >= 20 and oom == "0", "resource guard"


def episode(name, clips=1, **setting):
    if name not in state:
        state[name] = lab.new_episode(api, f"H3-3b test {name}", clips=clips)
        save()
    if setting is not None:
        lab.switch(api, state[name]["episode_id"], **setting)
    return state[name]


def detail(cid):
    return lab.check(api.get(f"{API}/review/candidates/{cid}/detail"), "detail")


def wait(cid, label):
    started = time.time()
    while time.time() - started < 1500:
        status = detail(cid)["status"] if "status" in detail(cid) else detail(cid)["candidate"]["status"]
        if status in ("REVIEW_PENDING", "FAILED", "APPROVED", "REJECTED"):
            return status
        time.sleep(10)
    raise SystemExit(f"{label}: render timeout")


def finish(cid, label, record, submit=True):
    if submit:
        lab.check(api.post(f"{API}/planning/candidates/{cid}/submit"), f"submit {label}")
    status = wait(cid, label)
    d = detail(cid)
    art = (d.get("output_metadata") or {}).get("video_artifact") or {}
    record.update(candidate_id=cid, status=status, label=label, at=time.strftime("%H:%M:%S"))
    if art.get("filename"):
        src = f"{OUTPUT}/{art.get('subfolder') or ''}/{art['filename']}"
        (W / "videos").mkdir(exist_ok=True)
        shutil.copyfile(src, W / "videos" / f"{label}.mp4")
        record["video"] = str(W / "videos" / f"{label}.mp4")
    return status


def log(record):
    with LOG.open("a") as f:
        f.write(json.dumps(record) + "\n")
    print(record["label"], record["status"], flush=True)


def reject(cid):
    lab.check(api.post(f"{API}/review/candidates/{cid}/reject", json={"reason": "H3-3b test render, never canonical"}), "reject")


def done(label):
    return any(r["label"] == label for r in rows())


def guard():
    assert len(rows()) < CAP, "render cap reached"
    h3_test_flag.arm(45, note="H3-3b")


def render(label, clip_id, spec, seed, group, keep=False):
    if done(label):
        return
    guard()
    prepared = lab.check(lab.prepare(api, clip_id, spec, seed, label), f"prepare {label}")
    cid = prepared["candidate_id"]
    record = {"group": group, "seed": seed, "clip_id": clip_id, "lines": [[t["speaker_key"], t["text"]] for t in spec["dialogue_turns"]]}
    status = finish(cid, label, record)
    log(record)
    if status == "REVIEW_PENDING" and not keep:
        reject(cid)
    assert status != "FAILED", f"{label} failed"


def d1():
    ep = episode("D1")
    spec = lab.spec([("s1", "I finally saw it myself.")], blocking=False, delivery="FAST_URGENT")
    for seed in SEEDS:
        render(f"D1_{seed}", ep["clip_ids"][0], spec, seed, "D1")


def d2():
    ep = episode("D2")
    spec = lab.spec(TWO, shot_plan="continuous_two_shot")
    for numbering in ("roster", "speaking"):
        for audio in ("original", "derived"):
            health(f"D2 {numbering}/{audio}")
            lab.switch(api, ep["episode_id"], numbering=numbering, reference_audio=audio)
            for seed in SEEDS:
                render(f"D2_{numbering}_{audio}_{seed}", ep["clip_ids"][0], spec, seed, f"D2 {numbering}/{audio}")


def d3():
    ep = episode("D3")
    spec = lab.spec(TWO)
    for seed in SEEDS:
        render(f"D3_{seed}", ep["clip_ids"][0], spec, seed, "D3")


def d5():
    ep = episode("D5", scene_id="harbor_empty")
    spec = lab.spec([], blocking=False, actions="Water moves along the quay.", ending_state="The harbor rests in evening light.")
    for seed in SEEDS[:4]:
        render(f"D5_{seed}", ep["clip_ids"][0], spec, seed, "D5")


import uuid
EP7_CLIP, EP7_PARENT = str(uuid.UUID('d5bef6c2d8dd48789bbf768f0d42f00d')), str(uuid.UUID('e99e96a10e6144cca25950053897f842'))


def reroll(label, parent):
    if done(label):
        return next(r for r in rows() if r["label"] == label)
    guard()
    out = lab.check(api.post(f"{API}/review/candidates/{parent}/reroll"), f"reroll {label}")
    cid = out["candidate_id"]
    record = {"group": "D6", "seed": out["seed"], "parent": parent, "lines": [["s1", "I finally saw it myself."]]}
    status = finish(cid, label, record, submit=False)
    d = detail(cid)
    log(record)
    if status == "REVIEW_PENDING":
        reject(cid)
    assert status != "FAILED", f"{label} failed"
    return record


def d6():
    first = reroll("D6_off_legacy", EP7_PARENT)
    if "D6_revision" not in state:
        out = lab.check(api.post(f"{API}/clips/{EP7_CLIP}/recompile-prompt", json={"scene_id": "harbor"}), "recompile")
        state["D6_revision"] = {"revision": out["revision"], "source": out["source_candidate_id"], "sha": out["prompt_sha256"],
                                "frames": out["compile"]["frames"], "prompt": out["prompt"]}
        save()
    reroll("D6_after_recompile", first["candidate_id"])


D4_LINES = [("s2", "I saved this spot just for us."), ("s1", "You really waited here the whole afternoon?"),
            ("s2", "Of course I waited for you.")]


def d4():
    ep = episode("D4", clips=3)
    for n, (clip_id, line) in enumerate(zip(ep["clip_ids"], D4_LINES), 1):
        label = f"D4_clip{n}"
        if n == 2:  # later clips continue the same scene
            tree = state["D4"]
            patch_scene_to_continuation(tree["episode_id"])
        if not done(label):
            spec = lab.spec([line])
            if n > 1:
                spec["continuity"] = "The harbor rail setting continues."
                spec["planned_ending_state"]["continuity_notes"] = spec["continuity"]
                spec["planned_ending_state"]["environment_state"]["scene_continuity_mode"] = "SAME_SCENE"
            render(label, clip_id, spec, 93100 + n, "D4", keep=True)
        cid = next(r["candidate_id"] for r in rows() if r["label"] == label)
        if n < 3 and detail(cid)["status"] != "APPROVED":
            lab.check(api.post(f"{API}/review/candidates/{cid}/approve", json={"exit_condition_met": False, "checklist": {"ending_matches_planned": True}, "ending_confirmation": "MATCHES_PLANNED"}), f"approve {label}")
            print(label, "approved (temporary, test episode)", flush=True)


def patch_scene_to_continuation(episode_id):
    if state.get("D4_scene_patched"):
        return
    tree = lab.check(api.get(f"{API}/story/episodes/{episode_id}/structure"), "structure") if False else None
    import sqlite3
    db = sqlite3.connect("file:/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db?mode=ro", uri=True)
    scene_id = db.execute("select s.id from scenes s join acts a on a.id=s.act_id where a.episode_id=?",
                          (episode_id.replace("-", ""),)).fetchone()[0]
    revision = 0
    for _ in range(3):
        r = api.patch(f"{API}/story/scenes/{lab.dashed(scene_id)}", json={
            "transition": {"execution_transition": "SAME_SCENE_CONTINUATION"},
            "expected_revision": revision, "idempotency_key": f"h3_3b-d4-{revision}-{time.time()}"})
        if r.status_code == 409 and "found" in r.text:
            revision = int(r.text.split("found ")[1].split('"')[0])
            continue
        lab.check(r, "patch scene")
        break
    state["D4_scene_patched"] = True
    save()


def d4_cleanup():
    ep = state["D4"]
    for r in rows():
        if r["group"] == "D4" and detail(r["candidate_id"])["status"] != "REJECTED":
            res = api.post(f"{API}/review/candidates/{r['candidate_id']}/reject", json={"reason": "H3-3b D4 test chain, never canonical"})
            print("reject", r["label"], res.status_code, res.text[:200])
    for name, value in state.items():
        if isinstance(value, dict) and "episode_id" in value:
            res = api.post(f"{API}/studio/episodes/{value['episode_id']}/archive")
            print("archive", name, res.status_code)


if __name__ == "__main__":
    lab.setup_registry(api)
    for group in sys.argv[1:]:
        health(group)
        globals()[group.lower()]()
    h3_test_flag.disarm(10)
