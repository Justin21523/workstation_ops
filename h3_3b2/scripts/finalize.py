import json, os, shutil, glob, hashlib, subprocess, time, pathlib
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b2")
s = json.load(open(W / "evidence/summary.json"))
result = {"task": "H3-3b2 (continued)", "date": "2026-12-04", "status": "COMPLETE_GATES_NOT_ALL_MET", "renders": s["renders"], "render_cap": 100, "oom": 0,
  "gates": {"D1_D4_voice_ge_95pct": "PASS", "all_text_pass": "FAIL", "previews_no_obvious_break": "PARTIAL", "D6_no_near_person": "PASS_AFTER_REROLL",
            "D7_laugh_present_not_spoken": "UNDETERMINED_NEEDS_LISTENING", "switch_off_unchanged": "PASS"},
  "D1_D4_voice": {"before": s["D1_D4_voice_before"], "after": s["D1_D4_voice_after"], "margin_min_median": s["D1_D4_margin_min_median"], "threshold": 0.186},
  "groups": s["groups"], "word_exact": json.load(open(W / "evidence/word_exact.json")), "laugh": json.load(open(W / "evidence/laugh.json")),
  "model_licenses": {
    "bs_roformer (model_bs_roformer_ep_317_sdr_12.9755.ckpt)": {"license": "no explicit license found", "noncommercial_or_unverified": True, "used_for": "Alberto cleaned reference"},
    "htdemucs_ft": {"license": "MIT code/weights; trained on research-only MUSDB18-HQ", "noncommercial_or_unverified": True, "used_for": "comparison only"},
    "speechbrain ECAPA voxceleb": {"license": "Apache-2.0", "noncommercial_or_unverified": False},
    "faster-whisper large-v3": {"license": "MIT", "noncommercial_or_unverified": False},
    "pyannote community-1": {"license": "CC-BY-4.0", "noncommercial_or_unverified": False}},
  "contains_noncommercial_or_unverified_components": True,
  "patches": ["h3_3b2_v32", "h3_3b2_fix1", "h3_3b2_fix2", "h3_3b2_fix3"], "db_revision": "h7i8j9k0l1m2", "db_backup": (W / "evidence/db_backup_dir.txt").read_text().strip(),
  "global_switch": "off", "committed": False, "test_episodes_archived": 26, "full_tests": "3 failed, 2290 passed, 30 skipped, 61 errors; same failset"}
json.dump(result, open(W / "result.json", "w"), indent=1, ensure_ascii=False)

ts = time.strftime("%Y%m%d_%H%M%S")
dl = pathlib.Path.home() / "Downloads"
review = dl / f"h3_3b2_review_{ts}"
review.mkdir()
for f in glob.glob(str(W / "listen/*.wav")):
    shutil.copy(f, review / os.path.basename(f))
for f in glob.glob(str(W / "previews/D[12347]_*.mp4")):
    shutil.copy(f, review / os.path.basename(f))
for name in ("D5_original_94001", "D5_original_94002", "D5_profile_94001", "D5_profile_94002"):
    shutil.copy(W / f"videos/{name}_try0.mp4", review / f"{name}.mp4")
shutil.copy(W / "h3_3b2_report.md", review / "h3_3b2_report.md")

prefix = f"h3_3b2_{ts}_"
sources = [W / "h3_3b2_report.md", W / "result.json", *sorted(W.glob("*.diff")), *sorted((W / "scripts").glob("*.py")), *sorted((W / "scripts").glob("*.sh")),
           *sorted(pathlib.Path("/mnt/c/ai_tools/voice_intake").glob("*.py")), pathlib.Path("/mnt/c/ai_tools/voice_intake/requirements.lock"),
           pathlib.Path("/mnt/c/ai_projects/agent_skills/trusted/voice-intake/SKILL.md"), *[pathlib.Path("/mnt/c/ai_tools/agent") / n for n in ("h3-3b2-undo.sh",)],
           W / "evidence/summary.json", pathlib.Path("/mnt/c/ai_projects/workstation_ops/docs/CURRENT_STATE.md"), pathlib.Path("/mnt/c/ai_projects/workstation_ops/docs/PRINCIPLES.md")]
for n in ("h3-dialogue-qc", "h3-people-qc", "h3-qc-autoreroll"):
    sources.append(pathlib.Path("/mnt/c/ai_tools/agent") / n)
sums, mapping = [], []
for src in sources:
    name = prefix + src.name + ("" if src.suffix else ".py.txt")
    target = dl / name
    assert not target.exists(), target
    shutil.copy(src, target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    assert digest == hashlib.sha256(src.read_bytes()).hexdigest()
    sums.append(f"{digest}  {name}"); mapping.append(f"{name}\t{src}")
for f in sorted(review.iterdir()):
    sums.append(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {review.name}/{f.name}")
(dl / f"{prefix}SOURCE_MAP.txt").write_text("\n".join(mapping) + "\n")
(dl / f"{prefix}SHA256SUMS.txt").write_text("\n".join(sums) + "\n")
check = subprocess.run(["sha256sum", "--quiet", "-c", f"{prefix}SHA256SUMS.txt"], cwd=dl, capture_output=True, text=True)
print(review, len(list(review.iterdir())), "files; flat", len(sources), "verify rc", check.returncode, check.stdout[:300])
hits = subprocess.run("grep -lE '[0-9]{17,20}|sk-[A-Za-z0-9]{20}|hf_[A-Za-z0-9]{20}' " + prefix + "*", shell=True, cwd=dl, capture_output=True, text=True).stdout
print("secret/id scan hits:", hits or "none")
