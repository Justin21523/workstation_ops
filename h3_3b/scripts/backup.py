import hashlib, pathlib, shutil, sys
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b"); D = pathlib.Path.home() / "Downloads"; ts = sys.argv[1]
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def put(prefix, files):
    sums, smap = [], []
    for src, name in files:
        dst = D / f"{prefix}_{name}"
        assert not dst.exists(), dst
        shutil.copyfile(src, dst); assert sha(dst) == sha(src)
        sums.append(f"{sha(dst)}  {dst.name}"); smap.append(f"{dst.name}\t{src}")
    (D / f"{prefix}_SHA256SUMS.txt").write_text("\n".join(sums) + "\n"); (D / f"{prefix}_SOURCE_MAP.txt").write_text("\n".join(smap) + "\n")
    print(prefix, len(sums), "files")
review = [W / f"videos/D3_{93000+i}.mp4" for i in range(1, 9)] + [W / f"videos/D2_{c}_{s}.mp4" for c in ("roster_original", "roster_derived", "speaking_original", "speaking_derived") for s in (93001, 93002)]
put(f"h3_3b_review_{ts}", [(p, p.name) for p in review])
files = [(W / n, n) for n in ("h3_3b_report.md", "result.json", "h3_3b_v31.diff", "h3_3b_link.diff", "h3_3b_tests.diff")]
files += [(p, f"script_{p.name}") for p in sorted((W / "scripts").iterdir()) if p.is_file()]
files += [(W / f"evidence/{n}", f"evidence_{n}") for n in ("renders.jsonl", "asr.json", "speaker.json", "mouth.json", "d4_chain.json", "state.json", "full_baseline.failset", "full_final.failset", "full_final.log", "original_audio_sha.txt", "derived_audio_sha.txt", "db_digest_pre.txt", "db_digest_post.txt")]
files += [(p, f"sheet_{p.name}") for p in sorted((W / "sheets").glob("*.jpg"))]
files += [(pathlib.Path("/mnt/c/ai_tools/agent/h3-3b-undo.sh"), "h3-3b-undo.sh"), (pathlib.Path("/mnt/c/ai_projects/workstation_ops/docs/CURRENT_STATE.md"), "CURRENT_STATE.md")]
put(f"h3_3b_{ts}", files)
