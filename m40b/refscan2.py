#!/usr/bin/env python3
"""M40B step 1 (read-only), v2 of refscan.py: graded references with grep -F (Aho-Corasick).

STRONG = live config/code: active systemd units (+drop-ins), Strata JSON + ai-llm scripts, ComfyUI workflows +
         extra_model_paths.yaml, h3 config, h3 sqlite (all tables EXCEPT model_artifacts rows with status DISCOVERED),
         /mnt/c/ai_tools code/config files, pi/hermes/opencode config files.
WEAK   = .bak/.disabled/.bad units, *.md/*.txt docs and bench corpora under ai_tools, h3 model_artifacts DISCOVERED rows
         (auto-scan registry of 2026-08-28, 964 of 976 rows), opencode/hermes session data.
HIST   = /mnt/c/ai_projects/*/benchmarks/p12, ~/p12_25_r9_campaign.
Keys per weight file (>= 10 MiB): same as refscan.py.  Output: refscan2_files.tsv (best grade per file + key + 1 source).
"""
import collections, glob, json, os, re, sqlite3, subprocess, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refscan as rs  # text_files, read, GENERIC_*, HEX, comfy_roots, aliases, R

R = rs.R
OUT = os.path.dirname(os.path.abspath(__file__))
H = os.path.expanduser("~")
CODE_EXT = {".sh", ".py", ".json", ".yaml", ".yml", ".toml", ".env", ".conf", ".ini", ".cfg", ".service", ".jinja", ".js", ".ts", ".mjs"}
DOC_EXT = {".md", ".txt"}


def files(roots, exts, skip=rs.SKIP_DIRS, noext=True):
    for r in roots:
        if os.path.exists(r):
            yield from rs.text_files(r, exts=exts, skip=skip, allow_noext=noext)


def is_disabled_unit(p):
    return bool(re.search(r"\.(bak|disabled|bad)", os.path.basename(p))) or "/disabled-backup" in p


def corpus():
    strong, strong_path, weak, hist = [], [], [], []
    for p in files([f"{H}/.config/systemd/user", "/etc/systemd/system"], CODE_EXT | {""}, skip={".git"}):
        (weak if is_disabled_unit(p) else strong).append(p)
    for p in files(["/mnt/c/ai_tools/ai-llm", f"{H}/strata_assets"], CODE_EXT, skip={"logs", ".git", "tokenizer"}):
        strong.append(p)
    for p in files(["/mnt/c/ai_tools/ai-llm"], DOC_EXT, skip={"logs"}, noext=False):
        weak.append(p)
    for p in files(["/mnt/c/ai_tools/comfyui/user", "/mnt/c/ai_tools/comfyui-rocm/user", "/mnt/c/ai_tools/comfyui-rocm/ComfyUI/user"],
                   {".json"}, skip={"__manager", ".git"}, noext=False):
        strong.append(p)
    strong += rs.CUR_SRC["comfyui_paths"]
    for p in files(rs.CUR_SRC["h3_config"], CODE_EXT):
        strong.append(p)
    for p in files(["/mnt/c/ai_tools"], CODE_EXT, skip=rs.SKIP_DIRS | {"ai-llm"}):
        strong_path.append(p)  # third-party trees: only full /mnt/c/ai_models paths are evidence
    for p in files(["/mnt/c/ai_tools"], DOC_EXT, skip=rs.SKIP_DIRS | {"ai-llm"}, noext=False):
        weak.append(p)
    for p in files([f"{H}/.pi", f"{H}/.hermes", f"{H}/.config/opencode"], {".json", ".yaml", ".yml", ".toml", ".env"},
                   skip=rs.SKIP_DIRS | {"sessions", "logs", "memories", "backups", "hermes-agent"}, noext=False):
        (weak if "cache" in os.path.basename(p).lower() else strong).append(p)
    for p in files([f"{H}/.hermes/backups"], CODE_EXT | DOC_EXT | {""}, skip={".git"}):
        weak.append(p)
    for p in files([f"{H}/.local/share/opencode", f"{H}/.hermes/sessions", f"{H}/.pi/agent/sessions"], CODE_EXT | DOC_EXT, skip={".git", "node_modules"}):
        weak.append(p)
    for p in files(rs.HIST_SRC["p12_hist"], CODE_EXT | DOC_EXT | {".log", ".tsv", ".csv"}, skip={".git", "node_modules", "venv", ".venv", "site-packages"}):
        hist.append(p)
    # h3 sqlite (read-only)
    db = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    s_txt, w_txt = [], []
    for (tbl,) in con.execute("select name from sqlite_master where type='table'"):
        cols = [r[1] for r in con.execute(f'pragma table_info("{tbl}")')]
        for row in con.execute(f'select * from "{tbl}"'):
            dst = s_txt
            if tbl == "model_artifacts" and row[cols.index("status")] == "DISCOVERED":
                dst = w_txt
            for v in row:
                if isinstance(v, str) and len(v) > 3:
                    dst.append(v)
    con.close()
    tmp = tempfile.mkdtemp(prefix="m40b_corpus_", dir=OUT)
    open(f"{tmp}/h3db_strong.txt", "w").write("\n".join(s_txt))
    open(f"{tmp}/h3db_weak.txt", "w").write("\n".join(w_txt))
    strong.append(f"{tmp}/h3db_strong.txt")
    weak.append(f"{tmp}/h3db_weak.txt")
    print(f"corpus files: strong={len(strong)} strong_path={len(strong_path)} weak={len(weak)} hist={len(hist)}", flush=True)
    return {"strong": strong, "strong_path": strong_path, "weak": weak, "hist": hist}, tmp


def grep_keys(keys_file, flist, tmp, tag):
    lst = f"{tmp}/{tag}.files"
    with open(lst, "wb") as f:
        for p in flist:
            f.write(p.encode() + b"\0")
    # -o prints each matched key; -H with filename so we can show one source
    out = subprocess.run(f"xargs -0 -n 500 grep -F -o -H -a -f {keys_file} -- < {lst} 2>/dev/null | sort -u",
                         shell=True, capture_output=True).stdout.decode("utf-8", "ignore")
    found = {}
    for line in out.splitlines():
        src, _, key = line.partition(":")
        found.setdefault(key, src)
    return found


def grade_of(ks, found):
    hit = next((k for k in ks if k in found["strong"]), None)
    if hit:
        return "strong", hit, found["strong"][hit]
    hit = next((k for k in ks if k.startswith("/mnt/c/") and k in found["strong_path"]), None)
    if hit:
        return "strong", hit, found["strong_path"][hit]
    hit = next((k for k in ks if k in found["strong_path"]), None)
    if hit:
        return "weak", hit, "name-only in third-party code: " + found["strong_path"][hit]
    hit = next((k for k in ks if k in found["weak"]), None)
    if hit:
        return "weak", hit, found["weak"][hit]
    hit = next((k for k in ks if k in found["hist"]), None)
    if hit:
        return "hist", hit, found["hist"][hit]
    return "none", "", ""


def main():
    srcs, tmp = corpus()
    roots = rs.comfy_roots()
    al = rs.aliases()
    prot = [l.strip() for l in open(f"{R}/_manifest/protected.txt") if l.strip() and not l.startswith("#")]
    cache = json.load(open(f"{R}/_manifest/scan_cache.json"))
    fkeys = {}
    for p, e in sorted(cache.items()):
        if e["size"] < rs.MIN or any(p.startswith(q + "/") for q in prot):
            continue
        keys = [p]
        anc = p
        while anc.startswith(R + "/"):
            for a in al.get(anc, []):
                keys.append(a + p[len(anc):])
                ab = os.path.basename(a)
                if anc == p and not rs.GENERIC_BASE.match(ab) and not rs.HEX.match(ab) and len(ab) >= 8:
                    keys.append(ab)
            anc = os.path.dirname(anc)
        b = os.path.basename(p)
        if not rs.GENERIC_BASE.match(b) and not rs.HEX.match(b) and len(b) >= 8:
            keys.append(b)
        rel = p[len(R) + 1:].split("/")
        for i in range(len(rel) - 1, 1, -1):
            d = R + "/" + "/".join(rel[:i])
            name = rel[i - 1]
            if d in roots:
                break
            if i >= 3:  # path-prefix evidence only below the category level (depth 1-2 = category, e.g. language/llm)
                keys += [d + "/", d + '"', d + "'"]
            else:       # depth 2: only the exact directory path (e.g. OLLAMA_MODELS=/mnt/c/ai_models/ollama/models")
                keys += [d + '"', d + "'"]
            if name.lower() not in rs.GENERIC_DIR and len(name) >= 6 and not rs.HEX.match(name):
                keys += [f"/{name}/", f'"{name}/', f"'{name}/"]
            m = re.match(r"models--([^/]+?)--(.+)$", name)
            if m:
                keys.append(f"{m.group(1)}/{m.group(2)}")
        fkeys[p] = [k for k in dict.fromkeys(keys) if "\n" not in k]
    allkeys = sorted({k for ks in fkeys.values() for k in ks})
    kf = f"{tmp}/keys.txt"
    open(kf, "w").write("\n".join(allkeys) + "\n")
    print(f"keys: {len(allkeys)} for {len(fkeys)} files", flush=True)
    found = {g: grep_keys(kf, srcs[g], tmp, g) for g in ("strong", "strong_path", "weak", "hist")}
    # pass 2: grep -o reports only the longest match at a position, so a short key hidden inside a longer key of
    # ANOTHER file could be missed.  Re-grep with only the keys of files that are not yet STRONG.
    for rnd in range(2):
        rest = sorted({k for p, ks in fkeys.items() if grade_of(ks, found)[0] != "strong" for k in ks})
        if not rest:
            break
        kf2 = f"{tmp}/keys_pass{rnd + 2}.txt"
        open(kf2, "w").write("\n".join(rest) + "\n")
        for g in ("strong", "strong_path", "weak", "hist"):
            for k, v in grep_keys(kf2, srcs[g], tmp, f"{g}_p{rnd + 2}").items():
                found[g].setdefault(k, v)
        print(f"pass {rnd + 2}: {len(rest)} keys re-checked", flush=True)
    print({g: len(v) for g, v in found.items()}, flush=True)
    with open(f"{OUT}/refscan2_files.tsv", "w") as f:
        f.write("path\tsize\tsha256\tinode\tref\tkey\tsource\n")
        cnt = collections.Counter()
        for p, ks in fkeys.items():
            grade, key, src = grade_of(ks, found)
            e = cache[p]
            cnt[grade] += e["size"]
            f.write(f"{p}\t{e['size']}\t{e['sha256']}\t{e['inode']}\t{grade}\t{key}\t{src}\n")
    print({g: round(v / 2**30, 1) for g, v in cnt.items()}, "GiB (path-level, before store dedup)")


if __name__ == "__main__":
    main()
