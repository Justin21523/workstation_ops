import json, shutil, glob, hashlib, subprocess, time, pathlib
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b4")
ev = lambda n: json.load(open(W / "evidence" / n))
rows = lambda n: [json.loads(l) for l in open(W / "evidence" / n)]
result = {"task": "H3-3b4", "date": "2026-12-05", "status": "COMPLETE_GATES_NOT_ALL_MET", "renders_total": 86, "global_switch": "off",
  "gates": {"first_render_success_ge_90": "PASS 23/24 (strict without human_review 13/24)", "complete_after_reroll": "PASS 24/24",
            "extra_speech_after_reroll": "PASS 0", "wrong_mouth_after_reroll": "PASS 0", "d8_short_reply_first_complete": "PASS 4/4",
            "empty_first_no_near_person_ge_3_of_4": "FAIL 2/4", "empty_after_reroll": "PASS 4/4 (distant figures in 2)",
            "join_speech_le_3lu": "PASS max 2.9", "speaker_gap_median": "PASS 0.29 s", "join_room_le_6db": "FAIL 5/10 speaker-change over",
            "switch_off_unchanged": "PASS"},
  "defaults_chosen": {"switch_mode": "short (video 5 / audio 5)", "empty_style": "positive + wide establishing shot", "lead_style": "budget", "scene_reference_image": "not enabled by default"},
  "section1_pairs": {"X1": rows("renders_s1.jsonl") and None, "scene_similarity": {"X1": 0.850, "X2": 0.979}, "identity_similarity": {"X1": 0.858, "X2": 0.838}},
  "empty_first": [{k: r[k] for k in ("label",)} | {"people": r["first"].get("people"), "largest": r["first"].get("largest_person_height")} for r in rows("renders_s3.jsonl")],
  "joins": {n: ev(f"joins_{n}.json") for n in ("cmp", "b3", "reg")}, "consistency": ev("consistency.json"),
  "tuning_set": ["H3-3b2/3b3 stored clips", "section 1 and 3 renders"], "holdout": ["section 5 regression (new seeds, same lines)"],
  "patches": ["h3_3b4_v34", "h3_3b4_fix1", "h3_3b4_fix2"], "test_episodes_archived": 40,
  "full_tests": "3 failed, 2304 passed, 30 skipped, 61 errors; same failset",
  "noncommercial_components": ["Qwen-Image-2.1 qwen-turbo (scene reference plate, test_baseline, not enabled by default)", "bs_roformer (voice reference cleaning, from H3-3b2)"]}
del result["section1_pairs"]["X1"]
json.dump(result, open(W / "result.json", "w"), indent=1, ensure_ascii=False)

ts, dl = time.strftime("%Y%m%d_%H%M%S"), pathlib.Path.home() / "Downloads"
review = dl / f"h3_3b4_review_{ts}"
review.mkdir()
copy = lambda src, name=None: shutil.copy(src, review / (name or pathlib.Path(src).name))
for key in ("D8_wow_97001", "D1_97001"):
    for s in ("X1", "X2"):
        copy(W / f"previews/cmp_{key}_{s}.mp4")
copy(W / "sheets/joins_X1.png"); copy(W / "sheets/joins_X2.png")
for v in ("E1", "E2", "E3", "E2w"):
    for i in (1, 2):
        copy(W / f"videos/{v}_9710{i}_try0.mp4", f"empty_{v}_9710{i}.mp4")
copy(W / "scene_ref/plate_qwen-turbo_42001.png", "scene_reference_selected.png")
for f in sorted(glob.glob(str(W / "previews/reg_*.mp4"))):
    copy(f)
for i in range(1, 5):
    copy(sorted(glob.glob(str(W / f"videos/D6_9810{i}_try*.mp4")))[-1], f"D6_9810{i}_final.mp4")
copy(W / "h3_3b4_report.md")

prefix = f"h3_3b4_{ts}_"
A, V, O = pathlib.Path("/mnt/c/ai_tools/agent"), pathlib.Path("/mnt/c/ai_tools/voice_intake"), pathlib.Path("/mnt/c/ai_projects/workstation_ops")
sources = [W / "h3_3b4_report.md", W / "result.json", *sorted((A / "h3-patches").glob("h3_3b4*/change.patch")), *sorted((W / "scripts").glob("*.py")),
           A / "dlg_align.py", A / "h3-qc-autoreroll", A / "h3-3b4-undo.sh", V / "vi_qc.py", W / "evidence/undo_rehearsal.log",
           pathlib.Path("/mnt/c/ai_projects/agent_skills/trusted/h3-studio/SKILL.md"), O / "docs/CURRENT_STATE.md", O / "docs/PRINCIPLES.md"]
sums, mapping = [], []
for src in sources:
    stem = f"{src.parent.name}_{src.name}" if src.name == "change.patch" else src.name
    name = prefix + stem + ("" if src.suffix else ".py.txt")
    target = dl / name
    assert not target.exists(), target
    shutil.copy(src, target)
    sums.append(f"{hashlib.sha256(target.read_bytes()).hexdigest()}  {name}"); mapping.append(f"{name}\t{src}")
sums += [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {review.name}/{f.name}" for f in sorted(review.iterdir())]
(dl / f"{prefix}SOURCE_MAP.txt").write_text("\n".join(mapping) + "\n")
(dl / f"{prefix}SHA256SUMS.txt").write_text("\n".join(sums) + "\n")
check = subprocess.run(["sha256sum", "--quiet", "-c", f"{prefix}SHA256SUMS.txt"], cwd=dl)
print(review, len(list(review.iterdir())), "files; flat", len(sources), "verify rc", check.returncode)
hits = subprocess.run("grep -lE '\\b[0-9]{17,20}\\b|sk-[A-Za-z0-9_]{30}|hf_[A-Za-z0-9]{25}' " + prefix + "*", shell=True, cwd=dl, capture_output=True, text=True).stdout
print("secret/id scan hits:", hits or "none")
