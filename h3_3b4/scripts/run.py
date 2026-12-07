"""H3-3b4 renders through the formal H3 API. Resumable: evidence/renders_<phase>.jsonl + state_<phase>.json. Cap 100 over all phases.
usage: run.py s1 D8 D1 | run.py s3 E | run.py reg D2:2 D3:2 D4:2 D8:1 D6 | run.py <phase> archive"""
import json, shutil, subprocess, sys, time, uuid
sys.path[:0] = ["/mnt/c/ai_projects/workstation_ops/h3_3b/scripts", "/mnt/c/ai_tools/ops/acceptance"]
import httpx, sqlite3
import h3_test_flag
import lab

W = __import__("pathlib").Path("/mnt/c/ai_projects/workstation_ops/h3_3b4")
PHASE = sys.argv[1]
LOG, STATE = W / f"evidence/renders_{PHASE}.jsonl", W / f"evidence/state_{PHASE}.json"
CAP, SEEDS = 100, [98001, 98002, 98003, 98004] if PHASE == "reg" else [97001, 97002]
API, OUTPUT = "/api/v1", "/mnt/c/ai_tools/comfyui/output"
api = httpx.Client(base_url="http://127.0.0.1:8000", timeout=900, trust_env=False)
state = json.loads(STATE.read_text()) if STATE.exists() else {}
A, B = "s2", "s1"   # Alberto, Luca
D1 = [(A, "I saved this spot just for us."), (B, "You really waited here all afternoon?"),
      (A, "Of course I waited for you."), (B, "That is the nicest thing ever.")]
LONG = "I walked all around the harbor this morning to find a quiet place for us."
REPLIES = {"wow": "Really? Wow.", "yes": "Yes!", "wait": "Wait, what?", "no": "No."}
GROUPS = {
    "D1": D1,
    "D2": [(A, "I walked around the whole harbor this morning to find a really perfect place for both of us."), (B, "Really? Wow.")],
    "D3": [(A, "Come and look at the water."), (B, "I have been watching it all day from the top of the stone wall."),
           (A, "Then you already know the secret.")],
    "D4": [(B, "Yesterday I found a tiny boat near the wall. It was old, but the paint was bright. I cleaned it with a wet cloth. "
               "Then I pushed it gently into the water. It floated for a moment and turned around. I think it likes this harbor.")],
    **{f"D8_{k}": [(A, LONG), (B, v)] for k, v in REPLIES.items()},
}
EXTRA = {}


def rows():
    return [json.loads(l) for l in LOG.read_text().splitlines()] if LOG.exists() else []


def renders():
    return sum(1 + json.loads(l).get("rerolls", 0) for f in (W / "evidence").glob("renders_*.jsonl") for l in f.read_text().splitlines())


def save():
    STATE.write_text(json.dumps(state, indent=1))


def log(record):
    print("   complete", record["complete_first"], "->", record["complete"], record["final"].get("head_missing"), record["final"].get("tail_missing"), "speech_in", record["final"].get("speech_in"))
    with LOG.open("a") as f:
        f.write(json.dumps(record) + "\n")
    print(record["label"], record.get("text"), record.get("voice"), record.get("people", ""), "rerolls", record.get("rerolls"), flush=True)


def check(r, label):
    return lab.check(r, label)


def health(group):
    assert api.get(f"{API}/health").json()["status"] == "ok", "H3 health"
    httpx.get("http://127.0.0.1:8188/system_stats", timeout=30, trust_env=False).raise_for_status()
    mem = int(next(l for l in open("/proc/meminfo") if l.startswith("MemAvailable")).split()[1]) / 1048576
    oom = subprocess.run("journalctl -k --since '2026-12-04 21:00' --no-pager 2>/dev/null | grep -ciE 'out of memory|oom-kill'",
                         shell=True, capture_output=True, text=True).stdout.strip()
    print(f"[{group}] health ok, MemAvailable {mem:.1f} GiB, OOM {oom}, renders {renders()}/{CAP}", flush=True)
    assert mem >= 20 and oom == "0", "resource guard"


def switch(eid, scene="harbor", **options):
    body = {"numbering": "speaking", "reference_audio": "profile", "allow_multi_voice": False, "auto_reroll": PHASE == "reg", **options}
    check(api.put(f"{API}/episodes/{eid}/prompt-compiler", json={"prompt_compiler": "v3", "default_scene_id": scene, "options": body}), "switch")


def episode(key, scene="harbor", **options):
    if key not in state:
        state[key] = lab.new_episode(api, f"H3-3b4 test {PHASE} {key}")
        save()
    switch(state[key]["episode_id"], scene, **options)
    return state[key]


def detail(cid):
    return check(api.get(f"{API}/review/candidates/{cid}/detail"), "detail")


def autoreroll(cid, enabled, eid):
    if enabled and renders() + 3 > CAP:  # never touch an Episode configured without reroll
        switch(eid, auto_reroll=False)
    done = subprocess.run(["/mnt/c/ai_tools/agent/h3-qc-autoreroll", cid], capture_output=True, text=True, timeout=5400)
    if done.returncode:
        raise SystemExit(f"qc {cid}: {done.stderr[-1500:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def copy_video(cid, name):
    art = (detail(cid).get("output_metadata") or {}).get("video_artifact") or {}
    (W / "videos").mkdir(exist_ok=True)
    shutil.copyfile(f"{OUTPUT}/{art.get('subfolder') or ''}/{art['filename']}", W / "videos" / f"{name}.mp4")


def render(label, group, clip_id, spec, seed, eid, reroll=True):
    """Prepare, submit, QC (+ reroll); returns the final record. Resumes from the log."""
    found = next((r for r in rows() if r["label"] == label), None)
    if found:
        return found
    assert renders() < CAP, "render cap reached"
    h3_test_flag.arm(90, note="H3-3b4")
    pending = state.setdefault("pending", {})
    if label not in pending:
        prepared = check(lab.prepare(api, clip_id, spec, seed, f"{label}_{uuid.uuid4().hex[:4]}"), f"prepare {label}")
        pending[label] = prepared["candidate_id"]
        save()
        check(api.post(f"{API}/planning/candidates/{pending[label]}/submit"), f"submit {label}")
    first = pending[label]
    outcome = autoreroll(first, reroll, eid)
    history = outcome["history"]
    final = outcome["final_candidate_id"]
    last = history[-1]
    for i, item in enumerate(history):
        copy_video(item["candidate_id"], f"{label}_try{i}")
    record = {"label": label, "group": group, "seed": seed, "clip_id": clip_id, "candidate_id": final, "first_candidate_id": first,
              "rerolls": outcome["rerolls"], "lines": [[t["speaker_key"], t["text"]] for t in spec["dialogue_turns"]],
              "first": history[0], "final": last, "complete_first": history[0].get("words_complete"), "complete": last.get("words_complete"), "text": last["text"], "voice": last["voice"], "people": last.get("people", ""),
              "at": time.strftime("%H:%M:%S")}
    log(record)
    return record


def approve(record, spec):
    cid = record["candidate_id"]
    if detail(cid)["status"] == "APPROVED":
        return
    turns = spec["dialogue_turns"]
    check(api.post(f"{API}/review/candidates/{cid}/approve", json={
        "exit_condition_met": False, "checklist": {"ending_matches_planned": True}, "ending_confirmation": "MATCHES_PLANNED",
        "actual_first_speaker": turns[0]["speaker_key"] if turns else None,
        "actual_last_speaker": turns[-1]["speaker_key"] if turns else None}), f"approve {record['label']}")


def reject(cid):
    r = api.post(f"{API}/review/candidates/{cid}/reject", json={"reason": "H3-3b4 test render, never canonical"})
    if r.status_code >= 300:
        print("reject", r.status_code, r.text[:200])


def scene_to_continuation(eid):
    db = sqlite3.connect("file:/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db?mode=ro", uri=True)
    scene_id = db.execute("select s.id from scenes s join acts a on a.id=s.act_id where a.episode_id=?", (eid.replace("-", ""),)).fetchone()[0]
    revision = 0
    for _ in range(4):
        r = api.patch(f"{API}/story/scenes/{lab.dashed(scene_id)}", json={
            "transition": {"execution_transition": "SAME_SCENE_CONTINUATION"},
            "expected_revision": revision, "idempotency_key": uuid.uuid4().hex})
        if r.status_code == 409 and "found" in r.text:
            revision = int(r.text.split("found ")[1].split('"')[0])
            continue
        check(r, "patch scene")
        return


def build_spec(group):
    group = group.rstrip("ab")
    lines = GROUPS[group]
    spec = lab.spec(lines, **EXTRA.get(group, {}))
    spec["present_subject_keys"] = ["s1", "s2"]
    return spec


def expand(key, group):
    ep = episode(key)
    if "segments" not in ep:
        spec = build_spec(group)
        out = check(api.post(f"{API}/clips/{ep['clip_ids'][0]}/expand-turns", json={"spec": spec}), "expand")
        segments = out["segments"] or [{"clip_id": ep["clip_ids"][0], "workflow_role": "INHERIT", "spec": spec}]
        ep["segments"] = segments
        save()
    return ep


def assemble(key, ep):
    run = check(api.post(f"{API}/review/episodes/{ep['episode_id']}/assembly/preview"), "assembly")
    ep["assembly"] = {"status": run["status"], "output": run.get("output_path"), "failures": run["qc_report"].get("failures"),
                      "warnings": run["qc_report"].get("warnings"),
                      "media": [{k: m.get(k) for k in ("trim", "speech", "leveling")} for m in run["qc_report"].get("media", [])]}
    if run.get("output_path"):
        (W / "previews").mkdir(exist_ok=True)
        path = run["output_path"] if run["output_path"].startswith("/") else f"/mnt/c/ai_projects/minimax-h3-comfyui/backend/{run['output_path']}"
        shutil.copyfile(path, W / "previews" / f"{key}.mp4")
    print(key, "assembly", run["status"], ep["assembly"]["failures"], flush=True)


def linked(ep, n):
    if n > 1 and not ep.get("patched"):
        scene_to_continuation(ep["episode_id"])
        ep["patched"] = True
        save()


def compare(group, seed):
    """Section 1: one shared previous Clip, then X1 (cut, START) and X2 (5-frame context) for the same segment and seed."""
    key = f"{group}_{seed}"
    if state.get(key, {}).get("done"):
        return
    ep = expand(key, group)
    for n, segment in enumerate(ep["segments"], 1):
        spec = segment["spec"]
        linked(ep, n)
        if n == 1:
            switch(ep["episode_id"])
            record = render(f"{key}_1", group, segment["clip_id"], spec, seed + 100, ep["episode_id"], reroll=False)
            approve(record, spec)
            continue
        switch(ep["episode_id"], switch_mode="start")
        x1 = render(f"{key}_{n}_X1", group, segment["clip_id"], spec, seed + 100 * n, ep["episode_id"], reroll=False)
        if detail(x1["candidate_id"])["status"] == "REVIEW_PENDING":
            reject(x1["candidate_id"])
        switch(ep["episode_id"], switch_mode="short")
        x2 = render(f"{key}_{n}_X2", group, segment["clip_id"], spec, seed + 100 * n, ep["episode_id"], reroll=False)
        approve(x2, spec)
    ep["done"] = True
    save()


def chain(group, seed):
    key = f"{group}_{seed}"
    if state.get(key, {}).get("done"):
        return
    ep = expand(key, group)
    for n, segment in enumerate(ep["segments"], 1):
        linked(ep, n)
        record = render(f"{key}_{n}", group, segment["clip_id"], segment["spec"], seed + 100 * n, ep["episode_id"])
        approve(record, segment["spec"])
    assemble(key, ep)
    ep["done"] = True
    save()


EMPTY = {"E1": ("harbor_empty", "negative"), "E2w": ("harbor_empty", "positive"), "E2": ("harbor_empty", "positive"), "E3": ("harbor_empty_ref", "positive")}


def empty(label, seed, variant, reroll):
    scene, style = EMPTY[variant]
    ep = episode(label, scene=scene, empty_style=style)
    spec = lab.spec([], blocking=False, actions="Water moves along the quay.", ending_state="The harbor rests in evening light.")
    record = render(label, variant, ep["clip_ids"][0], spec, seed, ep["episode_id"], reroll=reroll)
    if detail(record["candidate_id"])["status"] == "REVIEW_PENDING":
        reject(record["candidate_id"])


def archive():
    for name, value in state.items():
        if isinstance(value, dict) and "episode_id" in value:
            check(api.put(f"{API}/episodes/{value['episode_id']}/prompt-compiler", json={"prompt_compiler": "off", "default_scene_id": None, "options": {}}), "off")
            res = api.post(f"{API}/studio/episodes/{value['episode_id']}/archive")
            print("archive", name, res.status_code)


if __name__ == "__main__":
    for item in sys.argv[2:]:
        group, _, count = item.partition(":")
        if group == "archive":
            archive()
            continue
        health(group)
        if group == "E":
            for variant in ("E2w",):
                health(variant)
                for seed in (97101, 97102, 97103, 97104):
                    empty(f"{variant}_{seed}", seed, variant, reroll=False)
        elif group == "D6":
            for seed in (98101, 98102, 98103, 98104):
                empty(f"D6_{seed}", seed, __import__("os").environ["EMPTY_VARIANT"], reroll=True)
        else:
            groups = [f"D8_{k}" for k in REPLIES] if group == "D8" else [group]
            for seed in SEEDS[: int(count) if count else len(SEEDS)]:
                for name in groups:
                    health(f"{name} {seed}")
                    (compare if PHASE == "s1" else chain)(name, seed)
    h3_test_flag.disarm(10)
