#!/usr/bin/env python3
"""H3-2b lab: reuses the resumable H3-2 engine (direct ComfyUI renders, test flag, results.jsonl, h3-dialogue-qc).
usage: h3_2b_lab.py [--dry] <set: s8|S1|S2|S3|S4> <cond> [<cond> ...]   (exit 2 = health/OOM/memory abort or render cap)"""
import copy, json, os, queue, re, sys, threading, time
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/h3_2/scripts")
import h3_2_lab as m
H = "/mnt/c/ai_projects/workstation_ops/h3_2b"
H2 = "/mnt/c/ai_projects/workstation_ops/h3_2"
m.RES = RES = f"{H}/evidence/results.jsonl"
SEEDS = json.load(open(f"{H}/seeds.json"))
CAP = 140
LINE = m.LINE
LONG = "I used to think the world ended right where our little harbor stops."
EXPECTED = {"s8": LINE, "S1": "", "S2": LONG, "S3": "Really? Yeah. Promise?", "S4": "I finally saw it myself. And it was huge."}


def sub(v, old, new):
    assert v.count(old) >= 1, f"missing: {old!r}"
    return v.replace(old, new)


def edit(ap, fn):
    t = m.text_node(ap); t["inputs"]["value"] = fn(t["inputs"]["value"]); return ap


def set_frames(ap, seconds):
    """nearest legal frame count 17k+5 to seconds*24"""
    n = min((17 * k + 5 for k in range(1, 30)), key=lambda f: abs(f - round(seconds * 24)))
    ap["132"]["inputs"]["value"] = round(n / 24, 4)
    return n, n / 24


def detailed(v, body):
    a = v.index("detailed_description:\n"); b = v.index("\n\noverall_soundscape:")
    return v[:a] + "detailed_description:\n" + body + v[b:]


C6_SHOT = ("[Shot 1] Medium two-shot at the harbor rail. Luca turns his head slightly toward Alberto and speaks one short line; "
           "Alberto listens attentively with his mouth closed. The camera holds a steady static shot.")
C6_TAIL = ("Luca finishes speaking and his mouth closes; both remain quietly at the rail. Only <Subject 1> articulates speech; "
           "<Subject 2> remains silent with lips fully closed. NO additional intelligible dialogue occurs.")


# ---- part 2: one change each against the #79 prompt, length stays 5.17 s ------------------------------------------
def c6a(ap):     # timeline FORMAT only: "Timeline:" + [Xs-Ys] brackets; every sentence and boundary unchanged
    def f(v):
        v = sub(v, "Execution timeline:", "Timeline:")
        v, n = re.subn(r"(?m)^(\d+\.\d+)s-(\d+\.\d+)s:", r"[\1s-\2s]", v)
        assert n == 4, n
        return v
    return edit(ap, f)


def c6b(ap):     # remove planning prose only: Dramatic objective, Shot purpose, Director guidance, authorized end state, scene continuity mode
    def f(v):
        v, n1 = re.subn(r"(?m)^Dramatic objective:[^\n]*\n", "", v)
        v, n2 = re.subn(r" Shot purpose: coverage\.", "", v)
        v, n3 = re.subn(r" Director guidance:.*?scene continuity mode: SAME_SCENE\.", "", v)
        assert (n1, n2, n3) == (1, 1, 1), (n1, n2, n3)
        return v
    return edit(ap, f)


def c6c(ap):     # closing segment only
    def f(v):
        v, n = re.subn(r"(?m)^(3\.20s-5\.17s:)[^\n]*", lambda x: f"{x.group(1)} {C6_TAIL}", v)
        assert n == 1
        return v
    return edit(ap, f)


def c6d(ap):     # section headings only -> official integrated_multimodal_description layout; content unchanged
    def f(v):
        v = sub(v, "subject_definitions:\n", "integrated_multimodal_description:\n")
        for h in ("summary:\n", "retention_analysis:\n", "detailed_description:\n"):
            v = sub(v, "\n" + h, "\n")
        return v
    return edit(ap, f)


def c6e(ap):     # C6, but timeline segments carry no action narration: only ambient / silence around the line
    ap = m.c6(ap)
    def f(v):
        v = sub(v, "[0s-0.2s] Both characters are still, lips closed.", "[0s-0.2s] Ambient sound only.")
        v, n = re.subn(r"(?m)^\[1\.8s-5\.17s\][^\n]*", "[1.8s-5.17s] Ambient sound and silence only.", v)
        assert n == 1
        return v
    return edit(ap, f)


# ---- part 3: scenario coverage ------------------------------------------------------------------------------------
def base_silent():
    return json.load(open(f"{H}/evidence/api_prompt_silent_ep11.json"))


def s1c6(ap):
    return edit(ap, lambda v: detailed(v, "[Shot 1] Static wide shot of the small coastal harbor with stone walkways and distant water. "
                                          "The camera holds a steady static shot.\n\nTimeline:\n[0s-5.17s] Ambient sound only: gentle waves against the stone pier, "
                                          "soft distant gulls, wind through dry grass. NO intelligible dialogue occurs."))


def s2c0(ap):
    def f(v):
        v = sub(v, "deliver one short line of dialogue at a controlled pace Luca turns", "deliver one line of dialogue at a controlled pace Luca turns")
        v = sub(v, "speaks one short line at the harbor rail", "speaks one line at the harbor rail")
        v = sub(v, "0.20s-1.56s:", "0.20s-0.40s:")
        v = sub(v, "1.56s-3.20s:", "0.40s-4.90s:")
        v = sub(v, "3.20s-5.17s:", "4.90s-5.17s:")
        return sub(v, LINE, LONG)
    return edit(ap, f)


def s2c7s(ap):
    n, sec = set_frames(ap, 0.2 + 14 * 0.32 + 1.2)
    return edit(ap, lambda v: detailed(v, C6_SHOT.replace("one short line", "one line") + "\n\nTimeline:\n[0s-0.2s] Both characters are still, lips closed.\n"
                                          f"[0.2s-4.7s] <Subject 1> (S1) <Audio 1> says: <d>[English] {LONG}</d>.\n[4.7s-{sec:.2f}s] {C6_TAIL}"))


def base_two():
    """#79 START workflow + EP1 clip4 prompt re-bound as S1=Luca/<Audio 1>, S2=Alberto/<Audio 2>; second LoadAudio on ref_audio_1"""
    ap = m.base_ap()
    ap["301"] = {"class_type": "LoadAudio", "inputs": {"audio": "h3_2b_alberto_aud.mp4"}}
    ap["136"]["inputs"]["ref_audios.ref_audio_1"] = ["301", 0]
    v = m.text_node(m._detail_ap("EP1c4#1"))["inputs"]["value"]
    v = v.replace("(S1)", "(S#)").replace("(S2)", "(S1)").replace("(S#)", "(S2)")
    v = sub(v, "[video continuation]", "[reference generation]")
    v, n = re.subn(r" Previous approved ending \(canonical continuity evidence\):.*?continuity: Establishing two-shot, same harbor setting\.\.", "", v)
    assert n == 1
    v = sub(v, "3.10s-4.25s:", "3.10s-5.17s:")
    assert "<Subject 2> (S2) <Audio 2>" in v and "<Subject 1> (S1) <Audio 1>" in v
    m.text_node(ap)["inputs"]["value"] = v
    return ap


def s3c7s(ap):
    n, sec = set_frames(ap, 2.7 + 1.2)
    return edit(ap, lambda v: detailed(v, "[Shot 1] Medium two-shot at the harbor rail. Alberto leans in and asks; Luca answers; Alberto asks once more. "
        "The camera holds a steady static shot.\n\nTimeline:\n[0s-0.2s] Both characters are still, lips closed.\n"
        "[0.2s-0.9s] <Subject 2> (S2) <Audio 2> says: <d>[English] Really?</d>.\n[0.9s-1.15s] Mouths closed.\n"
        "[1.15s-1.75s] <Subject 1> (S1) <Audio 1> says: <d>[English] Yeah.</d>.\n[1.75s-2.0s] Mouths closed.\n"
        "[2.0s-2.7s] <Subject 2> (S2) <Audio 2> says: <d>[English] Promise?</d>.\n"
        f"[2.7s-{sec:.2f}s] Alberto finishes speaking and his mouth closes; both remain quietly at the rail. Only the named speaker articulates each line "
        "while the other keeps lips fully closed. NO additional intelligible dialogue occurs."))


def s4c7s(ap):
    n, sec = set_frames(ap, 4.0 + 1.2)
    return edit(ap, lambda v: detailed(v, C6_SHOT.replace("one short line", "two short lines with a pause between them") +
        "\n\nTimeline:\n[0s-0.2s] Both characters are still, lips closed.\n"
        f"[0.2s-1.8s] <Subject 1> (S1) <Audio 1> says: <d>[English] {LINE}</d>.\n[1.8s-2.8s] Luca's mouth closes; a quiet pause.\n"
        f"[2.8s-4.0s] <Subject 1> (S1) <Audio 1> says: <d>[English] And it was huge.</d>.\n[4.0s-{sec:.2f}s] {C6_TAIL}"))


keep = lambda ap: ap
SETS = {"s8": (m.base_ap, {"C6a": c6a, "C6b": c6b, "C6c": c6c, "C6d": c6d, "C6e": c6e}),
        "S1": (base_silent, {"C0": keep, "C6": s1c6}),
        "S2": (m.base_ap, {"C0": s2c0, "C7s": s2c7s}),
        "S3": (base_two, {"C0": keep, "C7s": s3c7s}),
        "S4": (m.base_ap, {"C7s": s4c7s})}


def finish(ap, set_name, cond, idx, seed):
    ap = m.finish(ap, cond, idx, seed)
    for n in ap.values():
        if n["class_type"] == "SaveVideo": n["inputs"]["filename_prefix"] = f"h3_2b_exp/h3_2b_{set_name}_{cond}_s{idx}_{str(seed)[-4:]}"
    return ap


def renders_so_far():
    return sum(1 for l in open(RES) if json.loads(l).get("type") == "render") if os.path.exists(RES) else 0


def unhealthy(c):
    return c["health"] != "ok" or c["oom"] != 0 or c["oom_kill"] != 0 or c["mem_available_gib"] < 6


def main():
    args = sys.argv[1:]; dry = args[:1] == ["--dry"]; args = args[dry:]
    set_name, conds = args[0], args[1:]
    basef, table = SETS[set_name]
    if dry:
        for cond in conds:
            ap = table[cond](basef())
            print(f"===== {set_name}/{cond} frames_a={ap['132']['inputs']['value']}"); print(m.text_node(ap)["inputs"]["value"])
        return
    q, lock = queue.Queue(), threading.Lock()
    th = threading.Thread(target=m.score, args=(q, lock)); th.start()
    done, rc = m.done_set(), 0
    count = renders_so_far()
    try:
        for cond in conds:
            todo = [(i, s) for i, s in enumerate(SEEDS[set_name], 1) if (cond, s, set_name) not in done]
            if not todo: continue
            c = m.checks(); c.update(type="check", before=f"{cond}/{set_name}", t=time.strftime("%H:%M:%S"))
            with lock: open(RES, "a").write(json.dumps(c) + "\n")
            print("CHECK", c, flush=True)
            if unhealthy(c): print("ABORT: unhealthy", c); rc = 2; break
            for idx, seed in todo:
                if count >= CAP: print("ABORT: render cap"); rc = 2; break
                m.h3_test_flag.arm(60, note=f"h3_2b {set_name} {cond}")
                ap = finish(table[cond](basef()), set_name, cond, idx, seed)
                try:
                    rec = m.render(ap, set_name, cond, idx, seed, EXPECTED[set_name])
                except Exception as e:
                    detail = e.read().decode()[:600] if hasattr(e, "read") else ""
                    rec = {"type": "render", "set": set_name, "cond": cond, "idx": idx, "seed": seed, "ok": False, "video": None, "error": f"{type(e).__name__}: {e} {detail}"}
                    print("ERROR", rec["error"], flush=True)
                count += 1
                rec["frames_a"] = ap["132"]["inputs"]["value"]
                if rec["video"]: q.put(rec)
                else:
                    with lock: open(RES, "a").write(json.dumps(rec) + "\n")
                    print("ABORT: render failed"); rc = 2; break
            if rc: break
    finally:
        q.put(None); th.join()
        c = m.checks(); c.update(type="check", after=f"{set_name}:{','.join(conds)}", t=time.strftime("%H:%M:%S"))
        open(RES, "a").write(json.dumps(c) + "\n"); print("CHECK", c)
        m.h3_test_flag.disarm(10)
    sys.exit(rc or (2 if unhealthy(c) else 0))


if __name__ == "__main__":
    main()
