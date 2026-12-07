#!/usr/bin/env python3
"""M40B step 4 (read-only): who references the step-4 archive candidates?

Corpus = systemd system/user units (+ drop-ins), every text file and symlink target in non-system PATH dirs,
~/.bashrc ~/.profile ~/.bash_aliases ~/.bash_profile, *.desktop (applications + autostart), the four CLI frontends'
configs, h3-studio config (/etc/h3-studio, backend/config, backend/src), ai-llm / ai-models / power / ai-llm-proxy /
workstation-agent / acceptance / comfyui yaml, user crontab.
Candidates = ai_projects/ai_workstation_migration, every dir under ai_projects/workstation_ops except m40b,
minimax-h3-comfyui/benchmarks/p12, and every top-level dir of /mnt/c/ai_tools.
Output refscan4.tsv: candidate | referenced path | referencing file | line (truncated)."""
import glob, os, re, subprocess, sys

H = os.path.expanduser("~")
OUT = os.path.dirname(os.path.abspath(__file__))
T = "/mnt/c/ai_tools"
WO = "/mnt/c/ai_projects/workstation_ops"


def is_text(p):
    try:
        with open(p, "rb") as f:
            return b"\0" not in f.read(8192)
    except OSError:
        return False


files, links = set(), []


def add(p):
    if os.path.islink(p):
        links.append((p, os.path.realpath(p)))
    if os.path.isfile(p) and os.path.getsize(p) < 5 << 20 and is_text(p) and ".bak" not in os.path.basename(p):
        files.add(os.path.realpath(p) if not os.path.islink(p) else p)


def walk(d, maxdepth=6, skip=("venv", ".venv", "node_modules", "__pycache__", "logs", ".git", "site-packages")):
    d0 = d.rstrip("/").count("/")
    for r, ds, fs in os.walk(d, followlinks=False):
        ds[:] = [x for x in ds if x not in skip and r.count("/") - d0 < maxdepth]
        for x in fs + [y for y in ds if os.path.islink(os.path.join(r, y))]:
            add(os.path.join(r, x))


for d in ("/etc/systemd/system", f"{H}/.config/systemd/user", "/etc/systemd/user"):
    walk(d, 3)
path_dirs = subprocess.run(["bash", "-lc", "echo $PATH"], capture_output=True, text=True).stdout.strip().split(":")
for d in dict.fromkeys(path_dirs):
    if d.startswith((H, "/opt", "/mnt", "/usr/local")) and os.path.isdir(d) and "/.pyenv/shims" not in d:
        for x in os.listdir(d):
            add(os.path.join(d, x))
for p in (".bashrc", ".profile", ".bash_aliases", ".bash_profile", ".zshrc"):
    add(f"{H}/{p}")
for p in glob.glob(f"{H}/.local/share/applications/*.desktop") + glob.glob(f"{H}/.config/autostart/*.desktop"):
    add(p)
for p in (glob.glob(f"{H}/.pi/agent/*.json") + glob.glob(f"{H}/.hermes/config.yaml") + glob.glob(f"{H}/.hermes/profiles/*/config.yaml")
          + glob.glob(f"{H}/.hermes/.env") * 0 + glob.glob(f"{H}/.config/opencode/*.json") + glob.glob(f"{H}/.claude-local*/settings*.json")):
    add(p)
for p in glob.glob("/etc/h3-studio/*"):
    add(p)
walk("/mnt/c/ai_projects/minimax-h3-comfyui/backend/config", 4)
walk("/mnt/c/ai_projects/minimax-h3-comfyui/backend/src", 8)
for d in ("ai-llm", "ai-models", "power", "ai-llm-proxy", "workstation-agent/config", "ops", "llm"):
    walk(f"{T}/{d}", 4)
add(f"{T}/comfyui/extra_model_paths.yaml")
add(f"{T}/dsh-workstation-run.sh")
cron = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout

cands = [("/mnt/c/ai_projects/ai_workstation_migration", "a")]
cands += [(f"{WO}/{x}", "a") for x in sorted(os.listdir(WO)) if os.path.isdir(f"{WO}/{x}") and x != "m40b"]
cands += [("/mnt/c/ai_projects/minimax-h3-comfyui/benchmarks/p12", "p12")]
cands += [(f"{T}/{x}", "b") for x in sorted(os.listdir(T)) if x not in ("_index",)]
rx = {c: re.compile(re.escape(c) + r"(?=[/\s\"':;,)\]}=|]|$)") for c, _ in cands}
tok = re.compile(r"(?:/mnt/c/ai_(?:projects|tools)/)[^\s\"'`;,)\]}|<>]*")
rows = []


def scan_text(src, text):
    for i, line in enumerate(text.splitlines(), 1):
        if "/mnt/c/ai_" not in line:
            continue
        for m in tok.finditer(line):
            p = m.group(0).rstrip(".:\\")
            for c, _ in cands:
                if p == c or p.startswith(c + "/"):
                    rows.append((c, p, src, i, line.strip()[:160]))


for f in sorted(files):
    try:
        scan_text(f, open(f, errors="replace").read())
    except OSError:
        pass
scan_text("crontab -l", cron)
for l, tgt in links:
    for c, _ in cands:
        if tgt == c or tgt.startswith(c + "/"):
            rows.append((c, tgt, l + " (symlink)", 0, ""))
seen = set()
with open(f"{OUT}/refscan4.tsv", "w") as o:
    o.write("candidate\tref_path\tsource\tline\ttext\n")
    for r in rows:
        k = (r[0], r[1], r[2])
        if k in seen:
            continue
        seen.add(k)
        o.write("\t".join(map(str, r)) + "\n")
refd = {r[0] for r in rows}
print(f"corpus files={len(files)} symlinks={len(links)} refs={len(seen)}")
for c, k in cands:
    srcs = sorted({os.path.basename(r[2]) for r in rows if r[0] == c})
    print(f"{k}\t{'REF' if c in refd else '---'}\t{c}\t{', '.join(srcs)[:200]}")
