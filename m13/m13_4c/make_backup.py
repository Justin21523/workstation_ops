"""Flat backup of the M13-4c round into ~/Downloads (new files only), user id masked, secret scan, SHA256SUMS, SOURCE_MAP."""
import glob, hashlib, json, os, re, sys
H = os.path.expanduser("~"); O = "/mnt/c/ai_projects/workstation_ops"; M = f"{O}/m13/m13_4c"; E = f"{M}/evidence"; A = "/mnt/c/ai_tools/agent"
T = open(f"{E}/ts.txt").read().strip(); P = f"{H}/Downloads/m13_4c_{T}_"; G = f"{H}/.hermes/plugins/discord-guard"
files = {
 "report.md": f"{O}/m13/m13_4c_report.md", "result.json": f"{O}/m13/m13_4c_result.json",
 "CURRENT_STATE.md": f"{O}/docs/CURRENT_STATE.md", "PRINCIPLES.md": f"{O}/docs/PRINCIPLES.md",
 "img_gen.py": "/mnt/c/ai_tools/media/img-gen/img_gen.py", "ltx_preview.py": "/mnt/c/ai_tools/media/ltx-preview/ltx_preview.py",
 "root_m13_4c.sh": f"{M}/root_m13_4c.sh", "chattr_new_assets.py": f"{M}/chattr_new_assets.py",
 "policy.py": f"{G}/policy.py", "discord_guard_init.py": f"{G}/__init__.py", "slash.py": f"{G}/slash.py", "discord_guard_plugin.yaml": f"{G}/plugin.yaml",
 "pw_gate.py": f"{A}/playwright/pw_gate.py", "pw-mcp-gated.py": f"{A}/playwright/pw-mcp-gated", "agent-job.py": f"{A}/agent-job",
 "h3-apply-patch.py": f"{A}/h3-apply-patch", "media-tmp-clean.py": f"{A}/media-tmp-clean",
 "config_masked.yaml": f"{H}/.hermes/config.yaml", "SOUL.md": f"{H}/.hermes/SOUL.md",
 "test_policy.py": f"{O}/m13/m13_4/test_policy.py", "preflight.py": f"{O}/m13/m13_4/preflight.py", "probe_bypass.py": f"{O}/m13/m13_4b/probe_bypass.py",
 "test_slash.py": f"{M}/test_slash.py", "chain_web.py": f"{M}/chain_web.py", "discord_commands.py": f"{M}/discord_commands.py",
 "webtest_form.html": "/mnt/c/ai_projects/agent_work/webtest/form.html",
}
for n in ("img-gen", "web-browse", "h3-studio", "ltx-preview"):
    files[f"skill_{n}.md"] = f"/mnt/c/ai_projects/agent_skills/trusted/{n}/SKILL.md"
for n in ("m13_4c", "m13_4c_public"):
    for f, new in (("change.patch", "change.patch"), ("manifest.json", "manifest.json"), ("SUMMARY.txt", "SUMMARY.txt")):
        files[f"h3patch_{n}_{new}"] = f"{A}/h3-patches/{n}/{f}"
for path in sorted(glob.glob(f"{E}/*.log")) + [f"{E}/after.txt", f"{E}/before.txt"]:
    files["evidence_" + os.path.basename(path)] = path
secrets = []
for key, value in re.findall(r"^([A-Z0-9_]*(?:TOKEN|KEY|SECRET|PASSWORD)[A-Z0-9_]*)=(.+)$", open(f"{H}/.hermes/.env").read(), re.M):
    value = value.strip().strip("\"'")
    if len(value) >= 12: secrets.append(value.encode())
def walk(node):
    if isinstance(node, dict):
        for v in node.values(): walk(v)
    elif isinstance(node, list):
        for v in node: walk(v)
    elif isinstance(node, str) and re.fullmatch(r"[\w-]{23,}\.[\w-]{6}\.[\w-]{27,}", node): secrets.append(node.encode())
walk(json.load(open(f"{H}/.openclaw/openclaw.json")))
patterns = re.compile(rb"[MNO][A-Za-z0-9_-]{23,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}|hf_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9]{24,}|tsk_[A-Za-z0-9_-]{20,}")
owner = re.search(r"(?m)^\s*approvers:\s*\n\s*-\s*[\"']?(\d{15,22})", open(f"{H}/.hermes/config.yaml").read()).group(1).encode()
out, bad = [], []
for name, src in files.items():
    data = open(src, "rb").read().replace(owner, b"...3499")
    if name == "config_masked.yaml":
        data = re.sub(rb"(?im)^(\s*[\w-]*(?:token|api_key|secret|password)[\w-]*:[ \t]*)(?![ \t]*$)(?!(?:true|false|null|\d+)[ \t]*$).+$", rb"\1***", data)
    if patterns.search(data) or any(v in data for v in secrets): bad.append(name); continue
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
hits = sum(open(p, "rb").read().count(owner) for p in glob.glob(P + "*"))
print(f"files {len(out) + 2}  secret values checked {len(secrets)}  hits 0  owner id left {hits}")
