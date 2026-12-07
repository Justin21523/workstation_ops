import glob, hashlib, os, re, subprocess, sys
H = os.path.expanduser("~"); O = "/mnt/c/ai_projects/workstation_ops"; M = f"{O}/m13/m13_6"; E = f"{M}/evidence"; F = f"{M}/files"; G = f"{H}/.hermes/plugins/discord-guard"
KIND = sys.argv[1]            # m13_6 | m13_closure
T = open(f"{E}/ts.txt").read().strip(); P = f"{H}/Downloads/{KIND}_{T}_"
S = "/mnt/c/ai_projects/agent_skills/trusted"; A = "/mnt/c/ai_tools/agent"
files = {}
if KIND == "m13_6":
    files.update({"report.md": f"{O}/m13/m13_6_report.md", "result.json": f"{O}/m13/m13_6_result.json", "root_m13_6.sh": f"{M}/root_m13_6.sh", "boot_verify.py": f"{M}/boot_verify.py",
      "ws-watch.py": f"{A}/ws-watch", "ws-scout.py": f"{A}/ws-scout", "ws-report-data.py": f"{A}/ws-report-data", "openclaw-task.py": f"{A}/openclaw-task",
      "skill-promote.py": f"{A}/skill-promote", "fx.py": f"{A}/fx", "kwin-mcp-hermes.sh": f"{A}/kwin-mcp/kwin-mcp-hermes",
      "ws-swap-recycle.sh": f"{F}/ws-swap-recycle", "agent-netguard-lan6.py": f"{F}/agent-netguard-lan6", "agent-netguard-lan6.service": f"{F}/agent-netguard-lan6.service",
      "agent-netguard-lan6.timer": f"{F}/agent-netguard-lan6.timer", "90-agent-netguard.sh": f"{F}/90-agent-netguard", "sudoers-ws-swap-recycle.txt": f"{F}/sudoers-ws-swap-recycle",
      "ws-watch.service": f"{F}/ws-watch.service", "ws-watch.timer": f"{F}/ws-watch.timer",
      "bridge_tools.py": f"{G}/bridge_tools.py", "policy.py": f"{G}/policy.py", "discord_guard_init.py": f"{G}/__init__.py", "SOUL.md": f"{H}/.hermes/SOUL.md",
      "skill_desktop.md": f"{S}/desktop/SKILL.md", "skill_skill-promote.md": f"{S}/skill-promote/SKILL.md", "skill_workstation-status.md": f"{S}/workstation-status/SKILL.md",
      "hermes_config_masked.yaml": f"{H}/.hermes/config.yaml", "cron_old_export.json": glob.glob("/mnt/c/ai_projects/agent_work/archive/old_cron_*.json")[0],
      "test_policy.py": f"{O}/m13/m13_4/test_policy.py", "preflight.py": f"{O}/m13/m13_4/preflight.py", "CURRENT_STATE.md": f"{O}/docs/CURRENT_STATE.md", "PRINCIPLES.md": f"{O}/docs/PRINCIPLES.md"})
    for p in glob.glob(f"{E}/*.log") + glob.glob(f"{E}/p*.txt"): files["evidence_" + os.path.basename(p)] = p
else:
    files.update({"M13_closure.md": f"{O}/m13/M13_closure.md", "report_m13_6.md": f"{O}/m13/m13_6_report.md", "result_m13_6.json": f"{O}/m13/m13_6_result.json",
      "CURRENT_STATE.md": f"{O}/docs/CURRENT_STATE.md", "PRINCIPLES.md": f"{O}/docs/PRINCIPLES.md", "root_m13_6.sh": f"{M}/root_m13_6.sh", "root_m13_5.sh": f"{O}/m13/m13_5/root_m13_5.sh",
      "hermes_config_masked.yaml": f"{H}/.hermes/config.yaml", "openclaw_config_masked.json": f"{O}/m13/m13_5/evidence/openclaw_config_masked.json", "SOUL.md": f"{H}/.hermes/SOUL.md",
      "cron_old_export.json": glob.glob("/mnt/c/ai_projects/agent_work/archive/old_cron_*.json")[0]})
    for k, (nm, pth) in {"s1": ("ws-watch.py", f"{A}/ws-watch"), "s2": ("skill-promote.py", f"{A}/skill-promote"), "s3": ("openclaw-task.py", f"{A}/openclaw-task")}.items(): files[nm] = pth
    for sk in sorted(os.listdir(S)): files[f"skill_{sk}.md"] = f"{S}/{sk}/SKILL.md"
secrets = []
for path in (f"{H}/.hermes/.env", f"{H}/.config/ai-secrets/openclaw-hooks.env"):
    for key, v in re.findall(r"^([A-Z0-9_]*(?:TOKEN|KEY|SECRET|PASSWORD)[A-Z0-9_]*)=(.+)$", open(path).read(), re.M):
        v = v.strip().strip("\"'")
        if len(v) >= 12: secrets.append(v.encode())
pat = re.compile(rb"[MNO][A-Za-z0-9_-]{23,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}|hf_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9]{24,}|tsk_[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}")
owner = b"1398257678689763499"
out, bad = [], []
for name, src in files.items():
    data = open(src, "rb").read().replace(owner, b"...3499")
    if name == "hermes_config_masked.yaml":
        data = re.sub(rb"(?im)^(\s*[\w-]*(?:token|api_key|secret|password)[\w-]*:[ \t]*)(?![ \t]*$)(?!(?:true|false|null|\d+)[ \t]*$).+$", rb"\1***", data)
    if pat.search(data) or any(v in data for v in secrets): bad.append(name); continue
    out.append((name, src, data))
if bad: sys.exit(f"secret scan hit, nothing written: {bad}")
if glob.glob(P + "*"): sys.exit("prefix exists, not overwriting")
sums, smap = [], []
for name, src, data in out:
    with open(P + name, "xb") as f: f.write(data)
    sums.append(f"{hashlib.sha256(data).hexdigest()}  {os.path.basename(P + name)}"); smap.append(f"{os.path.basename(P + name)}\t{src}")
mp = "\n".join(smap) + "\n"
open(P + "SOURCE_MAP.txt", "x").write(mp)
sums.append(f"{hashlib.sha256(mp.encode()).hexdigest()}  {os.path.basename(P)}SOURCE_MAP.txt")
open(P + "SHA256SUMS.txt", "x").write("\n".join(sums) + "\n")
print(f"{KIND}: {len(out) + 2} files, secrets checked {len(secrets)}, owner id left {sum(open(p,'rb').read().count(owner) for p in glob.glob(P+'*'))}")
