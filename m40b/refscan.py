#!/usr/bin/env python3
"""M40B step 1 (read-only): which model files under /mnt/c/ai_models are referenced anywhere?

Corpus CUR (counts as a reference): user systemd units + drop-ins, /etc/systemd/system, Strata JSON + ai-llm scripts
(/mnt/c/ai_tools/ai-llm, ~/strata_assets *.json), ComfyUI user workflows + extra_model_paths.yaml, h3-studio config
(/etc/h3-studio, backend .env, backend resources/config) and its sqlite DB (opened mode=ro), text scripts/configs under
/mnt/c/ai_tools (venv/site-packages/node_modules/.git excluded), pi/hermes/opencode configs.
Corpus HIST (reported as 'only historical'): /mnt/c/ai_projects/*/benchmarks/p12, ~/p12_25_r9_campaign.

A weight file (>= 10 MiB) is REFERENCED when any of its keys occurs in the corpus (conservative: substring match):
full path, path of any symlink alias (in ai_models / ComfyUI model dirs), non-generic basename, distinctive ancestor
directory names / ancestor paths below the category level (ComfyUI roots are NOT evidence), HF repo id 'org/name'.
Writes refscan_files.tsv and refscan_units.json.
"""
import collections, glob, json, os, re, sqlite3, sys

R = "/mnt/c/ai_models"
OUT = os.path.dirname(os.path.abspath(__file__))
MIN = 10 << 20
TEXT_EXT = {".sh", ".py", ".json", ".yaml", ".yml", ".toml", ".env", ".conf", ".ini", ".cfg", ".service", ".jinja", ".js", ".ts", ".mjs", ".md", ".txt"}
SKIP_DIRS = {"venv", ".venv", "env", "site-packages", "dist-packages", "node_modules", ".git", "__pycache__", "build", "dist",
             "output", "input", "temp", "logs", ".cache", "cache", "models", "__manager", "venv_strata", "sessions", "storage"}


def text_files(root, exts=TEXT_EXT, maxsize=2 << 20, skip=SKIP_DIRS, allow_noext=True):
    if os.path.isfile(root):
        yield root
        return
    for dp, dns, fns in os.walk(root, followlinks=False):
        dns[:] = [d for d in dns if d not in skip]
        for fn in fns:
            p = os.path.join(dp, fn)
            ext = os.path.splitext(fn)[1].lower()
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not os.path.isfile(p) or os.path.islink(p) or st.st_size > maxsize:
                continue
            if ext in exts or (allow_noext and ext == "" and st.st_size < (1 << 20)) or ".service" in fn or ".bak" in fn or ".disabled" in fn:
                yield p


def read(p):
    try:
        with open(p, "rb") as f:
            b = f.read()
        if b"\0" in b[:4096]:
            return ""
        return b.decode("utf-8", "ignore")
    except OSError:
        return ""


H = os.path.expanduser("~")
CUR_SRC = {
    "systemd_user": [f"{H}/.config/systemd/user"],
    "systemd_system": ["/etc/systemd/system"],
    "ai_llm_strata": ["/mnt/c/ai_tools/ai-llm", f"{H}/strata_assets"],
    "comfyui_workflows": ["/mnt/c/ai_tools/comfyui/user", "/mnt/c/ai_tools/comfyui-rocm/user", "/mnt/c/ai_tools/comfyui-rocm/ComfyUI/user"],
    "comfyui_paths": glob.glob("/mnt/c/ai_tools/comfyui*/extra_model_paths.yaml") + glob.glob("/mnt/c/ai_tools/comfyui-rocm/ComfyUI/extra_model_paths.yaml"),
    "h3_config": ["/etc/h3-studio", "/mnt/c/ai_projects/minimax-h3-comfyui/backend/.env",
                  "/mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/resources",
                  "/mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/core/config.py"],
    "ai_tools_scripts": ["/mnt/c/ai_tools"],
    "agents_cfg": [f"{H}/.pi", f"{H}/.hermes", f"{H}/.config/opencode", f"{H}/.local/share/opencode"],
}
HIST_SRC = {"p12_hist": glob.glob("/mnt/c/ai_projects/*/benchmarks/p12") + [f"{H}/p12_25_r9_campaign"]}


def build(srcs):
    blobs = {}
    for tag, roots in srcs.items():
        seen = 0
        for r in roots:
            if not os.path.exists(r):
                continue
            skip = SKIP_DIRS - {"models"} if tag != "ai_tools_scripts" else SKIP_DIRS
            if tag in ("comfyui_workflows",):
                skip = {"__manager", "node_modules", ".git"}
            for p in text_files(r, skip=skip):
                if p.startswith(R + "/"):
                    continue
                t = read(p)
                if t:
                    blobs[p] = (tag, t)
                    seen += 1
        print(f"  corpus {tag}: {seen} files", flush=True)
    return blobs


def h3_db_text():
    db = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db"
    out = []
    if not os.path.exists(db):
        return ""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    for (tbl,) in con.execute("select name from sqlite_master where type='table'"):
        try:
            for row in con.execute(f'select * from "{tbl}"'):
                for v in row:
                    if isinstance(v, str) and re.search(r"ai_models|\.(safetensors|gguf|ckpt|pth|pt|bin)\b", v):
                        out.append(v)
        except sqlite3.Error:
            pass
    con.close()
    return "\n".join(out)


GENERIC_BASE = re.compile(r"^(model|pytorch_model|diffusion_pytorch_model|tf_model|flax_model|consolidated|adapter_model|weights|"
                          r"model\.fp16|text_encoder|vae|unet|tokenizer|config|optimizer|scheduler|ema|last|best|final|checkpoint)"
                          r"([-_.][\w.-]*)?$", re.I)
HEX = re.compile(r"^(sha256[-:])?[0-9a-f]{32,64}$")
GENERIC_DIR = {"comfyui", "blobs", "snapshots", "refs", "split_files", "ltx", "vae", "text_encoder", "text_encoder_2", "unet",
               "transformer", "tokenizer", "tokenizer_2", "scheduler", "checkpoints", "diffusion_models", "text_encoders", "loras",
               "lora", "models", "model", "clip", "controlnet", "embeddings", "upscale", "diffusers", "stable-diffusion", "language",
               "llm", "vlm", "video", "audio", "vision", "diffusion", "huggingface", "hub", "image", "weights", "pretrained",
               "pretrained_v2", "fp8", "bf16", "fp16", "gguf", "main", "original", "image_encoder", "safety_checker",
               "feature_extractor", "prior", "decoder", "encoder", "speech_tokenizer", "xet", "datasets", "sdxl", "sd15",
               "manifests", "registry.ollama.ai", "library", "quantization", "rag", "reranker", "embedding", "sentence_transformers",
               "cache", "default", "assets", "tts", "asr", "rvc", "free-svc", "ollama", "audio_vae", "video_vae", "target", "release", "latest", "models_dir"}


def comfy_roots():
    roots = set()
    for y in CUR_SRC["comfyui_paths"]:
        for m in re.finditer(r"(/mnt/c/ai_models[^\s'\"]*)", read(y)):
            roots.add(m.group(1).rstrip("/"))
        base = re.search(r"base_path:\s*(\S+)", read(y))
    roots |= {R, f"{R}/video/minimax-h3/comfyui/diffusion_models", f"{R}/video/minimax-h3/comfyui/text_encoders",
              f"{R}/video/minimax-h3/comfyui/vae", f"{R}/video/minimax-h3/comfyui/loras", f"{R}/video/minimax-h3/comfyui/embeddings",
              f"{R}/video/wan/comfyui/diffusion_models", f"{R}/video/wan/comfyui/clip_vision"}
    return roots


def aliases():
    """realpath(target) -> [symlink paths] for symlinks in ai_models and ComfyUI model dirs."""
    al = collections.defaultdict(list)
    for root in [R, "/mnt/c/ai_tools/comfyui/models", "/mnt/c/ai_tools/comfyui-rocm/models", "/mnt/c/ai_tools/comfyui-rocm/ComfyUI/models"]:
        for dp, dns, fns in os.walk(root, followlinks=False):
            if dp.startswith(f"{R}/_store"):
                dns[:] = []
                continue
            for n in dns + fns:
                p = os.path.join(dp, n)
                if os.path.islink(p):
                    al[os.path.realpath(p)].append(p)
    return al


def main():
    print("building corpus ...", flush=True)
    cur = build(CUR_SRC)
    cur["<h3 sqlite ro>"] = ("h3_db", h3_db_text())
    hist = build(HIST_SRC)
    CUR_ALL = "\n".join(t for _, t in cur.values())
    HIST_ALL = "\n".join(t for _, t in hist.values())
    print(f"corpus CUR {len(CUR_ALL) / 1e6:.1f} MB, HIST {len(HIST_ALL) / 1e6:.1f} MB", flush=True)
    roots = comfy_roots()
    al = aliases()
    prot = [l.strip() for l in open(f"{R}/_manifest/protected.txt") if l.strip() and not l.startswith("#")]
    cache = json.load(open(f"{R}/_manifest/scan_cache.json"))
    keycache = {}

    def where(key):
        if key in keycache:
            return keycache[key]
        r = ("cur" if key in CUR_ALL else "hist" if key in HIST_ALL else None)
        if r == "cur":
            srcs = [p for p, (_, t) in cur.items() if key in t][:3]
        elif r == "hist":
            srcs = [p for p, (_, t) in hist.items() if key in t][:3]
        else:
            srcs = []
        keycache[key] = (r, srcs)
        return keycache[key]

    rows = []
    for p, e in sorted(cache.items()):
        if e["size"] < MIN or any(p.startswith(q + "/") for q in prot):
            continue
        keys = [p]
        real = os.path.realpath(p)
        # alias symlinks pointing at the file or any ancestor dir
        anc = p
        while anc.startswith(R + "/"):
            for a in al.get(anc, []):
                keys.append(a + p[len(anc):])
                keys.append(os.path.basename(a) if anc == p else os.path.basename(a))
            anc = os.path.dirname(anc)
        b = os.path.basename(p)
        if not GENERIC_BASE.match(b) and not HEX.match(b) and len(b) >= 8:
            keys.append(b)
        rel = p[len(R) + 1:].split("/")
        # ancestor dirs below category level
        for i in range(len(rel) - 1, 1, -1):
            d = R + "/" + "/".join(rel[:i])
            name = rel[i - 1]
            if d in roots:
                break
            keys.append(d + "/")
            keys.append(d + "\"")
            if name.lower() not in GENERIC_DIR and len(name) >= 6 and not HEX.match(name):
                keys.append(name)
            m = re.match(r"models--([^/]+?)--(.+)$", name)
            if m:
                keys.append(f"{m.group(1)}/{m.group(2)}")
        # ollama manifests: blobs referenced via model names
        found = None
        for k in dict.fromkeys(keys):
            w, s = where(k)
            if w == "cur":
                found = ("cur", k, s)
                break
            if w == "hist" and not found:
                found = ("hist", k, s)
        status = found[0] if found else "none"
        rows.append((p, e["size"], e["sha256"], e["inode"], status, found[1] if found else "", ";".join(found[2]) if found else ""))
    with open(f"{OUT}/refscan_files.tsv", "w") as f:
        f.write("path\tsize\tsha256\tinode\tref\tkey\tsources\n")
        for r in rows:
            f.write("\t".join(map(str, r)) + "\n")
    c = collections.Counter(r[4] for r in rows)
    print("files >= 10MiB:", dict(c))


if __name__ == "__main__":
    main()
