import json, shutil, glob, hashlib, subprocess, time, pathlib, collections
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b3")
load = lambda n: json.load(open(W / "evidence" / n))
rows = lambda n: [json.loads(l) for l in open(W / "evidence" / n)]
group = lambda rs: {g: {"clips": len(x), "renders": sum(1 + r["rerolls"] for r in x), "complete_first": sum(bool(r["complete_first"]) for r in x),
                        "complete_final": sum(bool(r["complete"]) for r in x)} for g in dict.fromkeys(r["group"] for r in rs) for x in [[r for r in rs if r["group"] == g]]}
result = {"task": "H3-3b3", "date": "2026-12-04", "status": "COMPLETE_GATES_NOT_ALL_MET",
    "gates": {"complete_before_reroll_ge_90": "PASS 24/26", "complete_after_reroll_100": "FAIL 25/26", "really_wow_after_reroll": "FAIL 3/4",
              "voice_ge_1_3s": "PASS 23/23", "no_wrong_mouth_after_reroll": "PASS (4 human_review)", "joins_le_6db": "FAIL 12/16",
              "d6_style_no_near_person": "PARTIAL 3/4", "switch_off_unchanged": "PASS"},
    "variant_comparison": group(rows("renders_cmp.jsonl")), "regression": group(rows("renders_reg.jsonl")), "lead_style_chosen": "breath",
    "text_rescore_h3_3b2": {"clips": 64, "pass": 56, "known_drops_caught": 8}, "mouth_confusion_tuning_set": load("mouth_eval.json")["confusion"],
    "joins_regression": load("joins_reg.json"), "commit": {k: load("commit.json")[k] for k in ("head_before", "commits", "excluded", "applied")},
    "model_licenses": {"open_clip ViT-B-32 laion2b_s34b_b79k": "MIT (code and weights card); trained on web-crawled LAION-2B",
                       "MediaPipe FaceLandmarker": "Apache-2.0", "inherited_voice_components": "see h3_3b2/result.json (bs_roformer: non-commercial/unverified)"},
    "noncommercial_components": ["bs_roformer (voice reference cleaning, from H3-3b2)"],
    "patches": ["h3_3b3_v33", "h3_3b3_fix1", "h3_3b3_fix2"], "global_switch": "off", "test_episodes_archived": 30,
    "full_tests": "3 failed, 2295 passed, 30 skipped, 61 errors; same failset"}
json.dump(result, open(W / "result.json", "w"), indent=1, ensure_ascii=False)

ts, dl = time.strftime("%Y%m%d_%H%M%S"), pathlib.Path.home() / "Downloads"
review = dl / f"h3_3b3_review_{ts}"
review.mkdir()
for f in glob.glob(str(W / "previews/D[234]_96*.mp4")):
    shutil.copy(f, review)
for i in range(1, 5):
    f = sorted(glob.glob(str(W / f"videos/D6_9600{i}_try*.mp4")))[-1]
    shutil.copy(f, review / f"D6_9600{i}_final.mp4")
dropped = [n for n, v in load("full_asr.json").items() if v["missing_in_saved"]] + ["D4_94001_2_try0"]
for n in dropped:
    shutil.copy(W / f"listen/head_{n}.wav", review)
    shutil.copy(W / f"work/full_{n}.wav", review / f"untrimmed_{n}.wav")
shutil.copy(W / "h3_3b3_report.md", review)

prefix = f"h3_3b3_{ts}_"
A, V = pathlib.Path("/mnt/c/ai_tools/agent"), pathlib.Path("/mnt/c/ai_tools/voice_intake")
sources = [W / "h3_3b3_report.md", W / "result.json", *sorted(W.glob("*.diff")), *sorted((W / "scripts").glob("*.py")), W / "scripts/run_full.sh",
           A / "h3-dialogue-qc", A / "h3-speaker-qc", A / "h3-qc-autoreroll", A / "dlg_align.py", A / "h3-3b3-undo.sh", V / "vi_qc.py", V / "vi_audio.py",
           pathlib.Path("/mnt/c/ai_projects/agent_skills/trusted/h3-studio/SKILL.md"), W / "evidence/commit.json", W / "evidence/undo_rehearsal.log",
           pathlib.Path("/mnt/c/ai_projects/workstation_ops/docs/CURRENT_STATE.md"), pathlib.Path("/mnt/c/ai_projects/workstation_ops/docs/PRINCIPLES.md")]
sums, mapping = [], []
for src in sources:
    name = prefix + src.name + ("" if src.suffix else ".py.txt")
    target = dl / name
    assert not target.exists(), target
    shutil.copy(src, target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    assert digest == hashlib.sha256(src.read_bytes()).hexdigest()
    sums.append(f"{digest}  {name}"); mapping.append(f"{name}\t{src}")
sums += [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {review.name}/{f.name}" for f in sorted(review.iterdir())]
(dl / f"{prefix}SOURCE_MAP.txt").write_text("\n".join(mapping) + "\n")
(dl / f"{prefix}SHA256SUMS.txt").write_text("\n".join(sums) + "\n")
check = subprocess.run(["sha256sum", "--quiet", "-c", f"{prefix}SHA256SUMS.txt"], cwd=dl, capture_output=True, text=True)
print(review, len(list(review.iterdir())), "files; flat", len(sources), "verify rc", check.returncode)
hits = subprocess.run("grep -lE '\\b[0-9]{17,20}\\b|sk-[A-Za-z0-9_]{30}|hf_[A-Za-z0-9]{25}' " + prefix + "*", shell=True, cwd=dl, capture_output=True, text=True).stdout
print("secret/id scan hits:", hits or "none")
