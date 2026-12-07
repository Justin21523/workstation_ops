import glob, hashlib, os, re, subprocess, sys
H = os.path.expanduser("~"); O = "/mnt/c/ai_projects/workstation_ops"; M = f"{O}/m13/m13_6c"; E = f"{M}/evidence"; F = f"{M}/files"; G = f"{H}/.hermes/plugins/discord-guard"
KIND = "m13_6c"
T = open(f"{E}/ts_backup.txt").read().strip(); P = f"{H}/Downloads/{KIND}_{T}_"
S = "/mnt/c/ai_projects/agent_skills/trusted"; A = "/mnt/c/ai_tools/agent"
files = {"report.md": f"{O}/m13/m13_6c_report.md", "result.json": f"{O}/m13/m13_6c_result.json", "M13_closure.md": f"{O}/m13/M13_closure.md", "CURRENT_STATE.md": f"{O}/docs/CURRENT_STATE.md",
  "ws-report-data.py": f"{A}/ws-report-data", "h3-week-data.py": f"{A}/h3-week-data", "trends-data.py": f"{A}/trends-data", "assets-week-data.py": f"{A}/assets-week-data",
  "maint-data.py": f"{A}/maint-data", "ws-scout.py": f"{A}/ws-scout", "config-backup.py": f"{A}/config-backup", "todo.py": f"{A}/todo", "ws-watch.py": f"{A}/ws-watch", "hermes-safe-update.py": f"{A}/hermes-safe-update",
  "morning_feed.sh": f"{H}/.hermes/scripts/morning_feed.sh", "h3_week_feed.sh": f"{H}/.hermes/scripts/h3_week_feed.sh", "trends_feed.sh": f"{H}/.hermes/scripts/trends_feed.sh",
  "assets_week_feed.sh": f"{H}/.hermes/scripts/assets_week_feed.sh", "maint_feed.sh": f"{H}/.hermes/scripts/maint_feed.sh", "ws_scout_feed.sh": f"{H}/.hermes/scripts/ws_scout_feed.sh",
  "config-backup.service": f"{F}/config-backup.service", "config-backup.timer": f"{F}/config-backup.timer", "policy.py": f"{G}/policy.py", "slash.py": f"{G}/slash.py",
  "SOUL.md": f"{H}/.hermes/SOUL.md", "skill_reports.md": f"{S}/reports/SKILL.md", "test_policy.py": f"{O}/m13/m13_4/test_policy.py", "cron_list.txt": f"{E}/cron_list.txt"}
for p in glob.glob(f"{E}/*.log"): files["evidence_" + os.path.basename(p)] = p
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
