"""Flat backup of the M13-4b round into ~/Downloads (new files only), user id masked, secret scan, SHA256SUMS, SOURCE_MAP."""
import glob, hashlib, os, re, sys
H = os.path.expanduser("~"); M = "/mnt/c/ai_projects/workstation_ops/m13"; E = f"{M}/m13_4b/evidence"
P = f"{H}/Downloads/m13_4b_20261201_175217_"
head = open("/mnt/c/ai_tools/agent/media-tmp-clean", errors="replace").readline()
clean_ext = ".sh" if "sh" in head and "python" not in head else ".py"
files = {
 "report.md": f"{M}/m13_4b_report.md", "result.json": f"{M}/m13_4b_result.json",
 "root_m13_4b.sh": f"{M}/m13_4b/root_m13_4b.sh", "policy.py": f"{H}/.hermes/plugins/discord-guard/policy.py",
 "discord_guard_init.py": f"{H}/.hermes/plugins/discord-guard/__init__.py", "discord_guard_plugin.yaml": f"{H}/.hermes/plugins/discord-guard/plugin.yaml",
 "test_policy.py": f"{M}/m13_4/test_policy.py", "preflight.py": f"{M}/m13_4/preflight.py", "probe_bypass.py": f"{M}/m13_4b/probe_bypass.py",
 "chain_check.py": f"{M}/m13_4b/chain_check.py", "agent-job.py": "/mnt/c/ai_tools/agent/agent-job",
 "hermes-safe-update.py": "/mnt/c/ai_tools/agent/hermes-safe-update", "media-tmp-clean" + clean_ext: "/mnt/c/ai_tools/agent/media-tmp-clean",
 "media-tmp-clean.service": f"{H}/.config/systemd/user/media-tmp-clean.service", "media-tmp-clean.timer": f"{H}/.config/systemd/user/media-tmp-clean.timer",
 "SOUL.md": f"{H}/.hermes/SOUL.md", "config_masked.yaml": f"{H}/.hermes/config.yaml",
 "CURRENT_STATE.md": "/mnt/c/ai_projects/workstation_ops/docs/CURRENT_STATE.md",
}
for s in ("asset3d", "ltx-preview", "motion3d"):
    files[f"skill_{s}.md"] = f"/mnt/c/ai_projects/agent_skills/trusted/{s}/SKILL.md"
for path in sorted(glob.glob(f"{E}/*.log")) + [f"{E}/h3_test_notification.json", f"{E}/tmp_top20.txt"]:
    files["evidence_" + os.path.basename(path)] = path
secrets = []
for env in (f"{H}/.hermes/.env",):
    for key, value in re.findall(r"^([A-Z0-9_]*(?:TOKEN|KEY|SECRET|PASSWORD)[A-Z0-9_]*)=(.+)$", open(env).read(), re.M):
        value = value.strip().strip("\"'")
        if len(value) >= 12: secrets.append(value.encode())
patterns = re.compile(rb"[MNO][A-Za-z0-9_-]{23,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}|hf_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9]{24,}|tsk_[A-Za-z0-9_-]{20,}")
owner = b"1398257678689763499"
out, bad = [], []
for name, src in files.items():
    data = open(src, "rb").read().replace(owner, b"...3499")
    if name == "config_masked.yaml":
        data = re.sub(rb"(?im)^(\s*[\w-]*(?:token|api_key|secret|password)[\w-]*:[ \t]*)(?![ \t]*$)(?!(?:true|false|null|\d+)[ \t]*$).+$", rb"\1***", data)
    if patterns.search(data) or any(v in data for v in secrets):
        bad.append(name); continue
    out.append((name, src, data))
if bad: sys.exit(f"secret scan hit, nothing written: {bad}")
if glob.glob(P + "*"): sys.exit("backup prefix already exists, not overwriting")
sums, smap = [], []
for name, src, data in out:
    with open(P + name, "xb") as f: f.write(data)
    sums.append(f"{hashlib.sha256(data).hexdigest()}  {os.path.basename(P + name)}"); smap.append(f"{os.path.basename(P + name)}\t{src}")
mp = "\n".join(smap) + "\n"
with open(P + "SOURCE_MAP.txt", "x") as f: f.write(mp)
sums.append(f"{hashlib.sha256(mp.encode()).hexdigest()}  {os.path.basename(P)}SOURCE_MAP.txt")
with open(P + "SHA256SUMS.txt", "x") as f: f.write("\n".join(sums) + "\n")
print(f"files {len(out) + 2}  secret values checked {len(secrets)}  hits 0")
