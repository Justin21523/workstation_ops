#!/usr/bin/env python3
"""H3-3a verification renders: compiler_v3 output wired into each clip's real workflow, direct to ComfyUI (H3 untouched).
usage: h3_3a_lab.py [--dry] <group> ...   groups: V1 V1fix V2e5 V2e6 V3 V3ctl V4 V5 V6   (exit 2 = abnormal check / render failure / cap 80)"""
import copy, json, os, queue, sqlite3, sys, threading, time
sys.dont_write_bytecode = True
H = "/mnt/c/ai_projects/workstation_ops/h3_3a"
H2, H2B = "/mnt/c/ai_projects/workstation_ops/h3_2", "/mnt/c/ai_projects/workstation_ops/h3_2b"
sys.path[:0] = [H, f"{H2}/scripts", f"{H2B}/scripts"]
import h3_2_lab as m
import h3_2b_lab as b
from compiler_v3 import compile_clip
from compiler_v3.roster import LUCA_ALBERTO
m.RES = RES = f"{H}/evidence/results.jsonl"
CAP = 80
CLIPS = json.load(open(f"{H}/compiler_v3/tests/fixtures_specs.json"))
S2 = json.load(open(f"{H2}/seeds.json")); S2B = json.load(open(f"{H2B}/seeds.json"))
FILES = {"s1": {"image": "h3_studio_774a1e21-de96-4bbb-82d5-2a19f870223e_v1_8745c39c325bec5e_luca_img.v1.png",
                "audio": "h3_studio_e2a1fd8d-3870-48b8-9c25-5767413aa77e_v1_04ff20c6c4fc1a5a_luca_aud.v1.mp4"},
         "s2": {"image": "h3_studio_03801912-b96b-4aee-90db-b726de350a34_v1_bdc20259d5fee53c_alberto_img.v1.png",
                "audio": "h3_2b_alberto_aud.mp4"}}


def clip(title_part, ep, idx):
    return next(c for c in CLIPS if title_part in c["episode_title"] and c["episode"] == ep and c["clip_index"] == idx)


def candidate_ap(c):
    db = sqlite3.connect("file:/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db?mode=ro", uri=True)
    return json.loads(db.execute("select workflow_snapshot_json from candidates where id=?", (c["candidate_id"],)).fetchone()[0])["api_prompt"]


# group: (clip, base workflow, mode, seeds [(tag, seed)], expected, fixed seconds or None)
def groups():
    ep7, ep1c4 = clip("FAST", 7, 1), clip("Qualification Suite", 1, 4)
    seeds = lambda name, xs, n=None: [(f"{name}{i}", s) for i, s in enumerate(xs[:n], 1)]
    detail = lambda n: (lambda: json.load(open(f"{H2}/evidence/detail_{n}.json"))["workflow_snapshot"]["api_prompt"])
    return {
        "V1": (ep7, m.base_ap, "START", seeds("s", S2["s8"]) + seeds("h", S2["hold8"]), m.LINE, None),
        "V1fix": (ep7, m.base_ap, "START", seeds("s", S2["s8"]), m.LINE, 5),
        "V2e5": (clip("SLOW", 5, 1), lambda: candidate_ap(clip("SLOW", 5, 1)), "START", seeds("e", S2["ep6"]), m.LINE, None),
        "V2e6": (clip("NATURAL", 6, 1), detail("EP6c1#3"), "START", seeds("e", S2["ep6"]), m.LINE, None),
        "V3": (ep1c4, m.base_ap, "START", seeds("s", S2B["S3"]), "Really? Yeah. Promise?", None),
        "V3ctl": (ep1c4, m.base_ap, "START", seeds("s", S2B["S3"], 1), "Really? Yeah. Promise?", None),
        "V4": (clip("Monitor", 11, 1), b.base_silent, "START", seeds("s", S2B["S1"]), "", None),
        "V5": (clip("Qualification Suite", 1, 2), detail("EP1"), "CONTINUE", seeds("s", S2["s8"], 4), "It was huge!", None),
        "V6": (clip("Last Light", 1, 1), lambda: candidate_ap(clip("Last Light", 1, 1)), "START",
               [(f"n{i}", s) for i, s in enumerate((610442017, 255901338, 904118273, 372650944), 1)], "", None),
        # round 2 (compiler v3-proto-2: location restored)
        "V1r": (ep7, m.base_ap, "START", seeds("h", S2["hold8"]), m.LINE, None),
        "V2e6r": (clip("NATURAL", 6, 1), detail("EP6c1#3"), "START", seeds("e", S2["ep6"]), m.LINE, None),
        "V3r": (ep1c4, m.base_ap, "START", seeds("s", S2B["S3"]), "Really? Yeah. Promise?", None),
    }


def wire(ap, out, seconds):
    """Put the compiled prompt, length and exactly the compiled references into the workflow."""
    node_id, node = next((k, n) for k, n in ap.items() if n["class_type"] == "MiniMaxH3ReferenceToVideo")
    for key in [k for k in node["inputs"] if k.startswith(("ref_images.", "ref_audios.", "ref_videos.", "ref_video_audios."))]:
        source = node["inputs"].pop(key)
        ap.pop(source[0], None)
    for kind, cls, field, prefix, keys in (("image", "LoadImage", "image", "ref_images.ref_image_", out["ref_images"]),
                                          ("audio", "LoadAudio", "audio", "ref_audios.ref_audio_", out["ref_audios"])):
        for i, key in enumerate(keys):
            nid = f"90{kind[0] == 'a':d}{i}"
            ap[nid] = {"class_type": cls, "inputs": {field: FILES[key][kind]}}
            node["inputs"][f"{prefix}{i}"] = [nid, 0]
    prompt = node["inputs"]["prompt"]
    if isinstance(prompt, list): ap[prompt[0]]["inputs"]["value"] = out["prompt"]
    else: node["inputs"]["prompt"] = out["prompt"]
    length = next(k for k, n in ap.items() if n["class_type"] == "PrimitiveFloat")
    ap[length]["inputs"]["value"] = seconds or out["clip_duration_value"]
    return ap


def main():
    args = sys.argv[1:]; dry = args[:1] == ["--dry"]; args = args[dry:]
    table = groups()
    q, lock = queue.Queue(), threading.Lock()
    th = None
    if not dry:
        th = threading.Thread(target=m.score, args=(q, lock)); th.start()
    done = m.done_set(); rc = 0; c = None
    count = sum(1 for l in open(RES) if json.loads(l).get("type") == "render") if os.path.exists(RES) else 0
    try:
        for g in args:
            spec_clip, base, mode, seeds, expected, fixed = table[g]
            out = compile_clip(spec_clip["spec"], LUCA_ALBERTO, mode, spec_clip["planned_frames"])
            assert not out["split_required"], g
            ap0 = wire(copy.deepcopy(base()), out, fixed)
            if g == "V3ctl":                    # control: same prompt and seed, second voice reference unplugged
                node = next(n for n in ap0.values() if n["class_type"] == "MiniMaxH3ReferenceToVideo")
                ap0.pop(node["inputs"].pop("ref_audios.ref_audio_1")[0])
            json.dump({"compiled": out, "api_prompt": ap0}, open(f"{H}/evidence/compiled_{g}.json", "w"), ensure_ascii=False, indent=1)
            node = next(n for n in ap0.values() if n["class_type"] == "MiniMaxH3ReferenceToVideo")
            print("GROUP", g, mode, "seconds", fixed or out["clip_duration_value"], "refs", sorted(k for k in node["inputs"] if "." in k), "n", len(seeds), flush=True)
            todo = [(t, s) for t, s in seeds if (g, s, g) not in done]
            if dry or not todo: continue
            c = m.checks(); c.update(type="check", before=g, t=time.strftime("%H:%M:%S"))
            with lock: open(RES, "a").write(json.dumps(c) + "\n")
            print("CHECK", c, flush=True)
            if b.unhealthy(c): print("ABORT: unhealthy"); rc = 2; break
            for tag, seed in todo:
                if count >= CAP: print("ABORT: cap"); rc = 2; break
                m.h3_test_flag.arm(60, note=f"h3_3a {g}")
                ap = m.finish(ap0, g, tag, seed)
                for n in ap.values():
                    if n["class_type"] == "SaveVideo": n["inputs"]["filename_prefix"] = f"h3_3a_exp/h3_3a_{g}_{tag}_{str(seed)[-4:]}"
                try:
                    text = out["prompt"]
                    rec = render(ap, g, tag, seed, expected, text)
                except Exception as e:
                    detail = e.read().decode()[:800] if hasattr(e, "read") else ""
                    rec = {"type": "render", "set": g, "cond": g, "idx": tag, "seed": seed, "ok": False, "video": None, "error": f"{type(e).__name__}: {e} {detail}"}
                    print("ERROR", rec["error"], flush=True)
                count += 1
                if rec["video"]: q.put(rec)
                else:
                    with lock: open(RES, "a").write(json.dumps(rec) + "\n")
                    print("ABORT: render failed"); rc = 2; break
            if rc: break
    finally:
        if th:
            q.put(None); th.join()
            c = m.checks(); c.update(type="check", after=",".join(args), t=time.strftime("%H:%M:%S"))
            open(RES, "a").write(json.dumps(c) + "\n"); print("CHECK", c)
            m.h3_test_flag.disarm(10)
            if b.unhealthy(c): rc = 2
    sys.exit(rc)


def render(ap, g, tag, seed, expected, text):
    import hashlib, uuid
    t0 = time.time()
    pid = m.post(f"{m.COMFY}/prompt", {"prompt": ap, "client_id": str(uuid.uuid4())})["prompt_id"]
    while True:
        h = m.get(f"{m.COMFY}/history/{pid}")
        if pid in h and h[pid].get("status", {}).get("completed") is not None: break
        if time.time() - t0 > 900: raise TimeoutError("render over 900 s")
        time.sleep(3)
    h = h[pid]
    files = [f"{i['subfolder']}/{i['filename']}" for o in h["outputs"].values() for k in ("images", "videos") for i in o.get(k, []) if str(i["filename"]).endswith(".mp4")]
    return {"type": "render", "set": g, "cond": g, "idx": tag, "seed": seed, "ok": h["status"].get("status_str") == "success", "video": files[0] if files else None,
            "wall_s": round(time.time() - t0, 1), "expected": expected, "prompt_sha": hashlib.sha256(text.encode()).hexdigest()[:12]}


if __name__ == "__main__":
    main()
