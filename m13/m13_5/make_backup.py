import glob, hashlib, json, os, re, subprocess, sys
H = os.path.expanduser("~"); O = "/mnt/c/ai_projects/workstation_ops"; M = f"{O}/m13/m13_5"; E = f"{M}/evidence"; F = f"{M}/files"; G = f"{H}/.hermes/plugins/discord-guard"
T = open(f"{E}/ts.txt").read().strip(); P = f"{H}/Downloads/m13_5_{T}_"
files = {"report.md": f"{O}/m13/m13_5_report.md", "result.json": f"{O}/m13/m13_5_result.json", "CURRENT_STATE.md": f"{O}/docs/CURRENT_STATE.md",
 "root_m13_5.sh": f"{M}/root_m13_5.sh", "openclaw-sandbox.sh": f"{F}/openclaw-sandbox", "openclaw-gateway.service": f"{F}/openclaw-gateway.service",
 "agent-guard.nft": f"{F}/agent-guard.nft", "agent-netguard.service": f"{F}/agent-netguard.service", "agent-netguard-lan6.py": f"{F}/agent-netguard-lan6",
 "openclaw-audit.py": f"{F}/openclaw-audit", "openclaw-audit.service": f"{F}/openclaw-audit.service", "sudoers-openclaw.txt": f"{F}/sudoers-openclaw",
 "openclaw-isolation-check.py": f"{F}/openclaw-isolation-check", "agent-exec.sh": f"{F}/agent-exec", "agent-kill.sh": "/mnt/c/ai_tools/agent/agent-kill",
 "plugin_index.js": f"{F}/m13-delivery/index.js", "plugin_manifest.json": f"{F}/m13-delivery/openclaw.plugin.json", "plugin_package.json": f"{F}/m13-delivery/package.json",
 "make_config.py": f"{M}/make_config.py", "workspace_AGENTS.md": f"{M}/AGENTS.md", "ws_probe.py": f"{M}/ws_probe.py", "test_cards.py": f"{M}/test_cards.py",
 "policy.py": f"{G}/policy.py", "discord_guard_init.py": f"{G}/__init__.py", "cards.py": f"{G}/cards.py", "slash.py": f"{G}/slash.py",
 "hermes_config_masked.yaml": f"{H}/.hermes/config.yaml", "SOUL.md": f"{H}/.hermes/SOUL.md", "skill_workstation-status.md": "/mnt/c/ai_projects/agent_skills/trusted/workstation-status/SKILL.md",
 "test_policy.py": f"{O}/m13/m13_4/test_policy.py", "preflight.py": f"{O}/m13/m13_4/preflight.py", "probe_bypass.py": f"{O}/m13/m13_4b/probe_bypass.py",
 "openclaw_config_masked.json": f"{E}/openclaw_config_masked.json"}
for path in sorted(glob.glob(f"{E}/*.log")) + sorted(glob.glob(f"{E}/o[0-9]_*.txt")) + [f"{E}/o7_system.txt", f"{E}/trusted_diff.txt", f"{E}/archive.sha256"]:
    files["evidence_" + os.path.basename(path)] = path
secrets = []
for key, value in re.findall(r"^([A-Z0-9_]*(?:TOKEN|KEY|SECRET|PASSWORD)[A-Z0-9_]*)=(.+)$", open(f"{H}/.hermes/.env").read(), re.M):
    if len(value.strip().strip("\"'")) >= 12: secrets.append(value.strip().strip("\"'").encode())
raw = subprocess.run(["tar", "-I", "zstd", "-xOf", open(f"{E}/archive_path.txt").read().strip(), ".openclaw/openclaw.json"], capture_output=True, check=True).stdout
def walk(n, path=""):
    if isinstance(n, dict): [walk(v, path + "." + k) for k, v in n.items()]
    elif isinstance(n, list): [walk(v, path) for v in n]
    elif isinstance(n, str) and len(n) >= 20 and re.search(r"(?i)token|secret|password|api_?key|auth|credential", path) and re.fullmatch(r"[\w.+/=-]+", n):
        secrets.append(n.encode())
walk(json.loads(raw))
pat = re.compile(rb"[MNO][A-Za-z0-9_-]{23,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}|hf_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9]{24,}|tsk_[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|\b[0-9a-f]{64}\b")
owner = re.search(r"(?m)^\s*approvers:\s*\n\s*-\s*[\"']?(\d{15,22})", open(f"{H}/.hermes/config.yaml").read()).group(1).encode()
out, bad = [], []
for name, src in files.items():
    data = open(src, "rb").read().replace(owner, b"...3499")
    if name == "hermes_config_masked.yaml":
        data = re.sub(rb"(?im)^(\s*[\w-]*(?:token|api_key|secret|password)[\w-]*:[ \t]*)(?![ \t]*$)(?!(?:true|false|null|\d+)[ \t]*$).+$", rb"\1***", data)
    if name == "evidence_archive.sha256": pass
    hit = patterns = pat.search(data)
    if hit and name != "evidence_archive.sha256" or any(v in data for v in secrets): bad.append(name); continue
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
print(f"files {len(out) + 2}  secret values checked {len(secrets)}  owner id left {sum(open(p, 'rb').read().count(owner) for p in glob.glob(P + '*'))}")
