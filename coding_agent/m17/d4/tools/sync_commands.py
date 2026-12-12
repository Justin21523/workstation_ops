#!/usr/bin/env python3
"""sync_commands.py [--dry-run]  : convert commands/*.md (single source) into each CLI's own custom-command format and location.
Formats verified from each CLI's own docs/source (see /mnt/c/ai_projects/workstation_ops/coding_agent/m17/d4/d4_report.md):
  opencode 1.x  ~/.config/opencode/command/<name>.md                       (frontmatter description; $ARGUMENTS)
  opencode 2.x  $OPENCODE_CONFIG_DIR/command/<name>.md                      (same)
  pi / pi-next  <PI_CODING_AGENT_DIR>/prompts/<name>.md                     (prompt templates -> /name; description, argument-hint; $ARGUMENTS)
  omp           /mnt/c/ai_tools/omp/agent/commands/<name>.md                (native slash commands)
  claude-local  $CLAUDE_CONFIG_DIR/commands/<name>.md                       (frontmatter description, argument-hint; $ARGUMENTS)
  hermes-local  no prompt-file commands (quick_commands = shell/alias only): test/commit/witness/engine become skills in a dedicated skills dir;
                plan/review/stop/handoff already exist as hermes built-ins (different wording, same intent) and are NOT overridden.
Existing files with the same name are backed up once as <file>.before_m17d4."""
import glob, json, os, re, shutil, sys
HERE = os.path.dirname(os.path.realpath(__file__)); SRC = f"{HERE}/commands"; DRY = "--dry-run" in sys.argv
HOME = os.path.expanduser("~"); manifest = []
HERMES_SKIP = {"plan", "review", "stop", "handoff"}
def targets():
    t = {"opencode1": [f"{HOME}/.config/opencode/command"], "opencode2": ["/mnt/c/ai_tools/opencode2/config/command"],
         "omp": ["/mnt/c/ai_tools/omp/agent/commands"], "claude-local": ["/mnt/c/ai_tools/agent-state/claude-local/commands"],
         "pi": [f"{HOME}/.pi/agent/prompts"]}
    for base in ("pi-local", "pi-next"):
        for d in glob.glob(f"/mnt/c/ai_tools/agent-state/{base}/*/"): t["pi"].append(f"{d}prompts")
    return t
def put(path, text, cli):
    if not DRY:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and not os.path.exists(path + ".before_m17d4") and open(path).read() != text: shutil.copy2(path, path + ".before_m17d4")
        open(path, "w").write(text)
    manifest.append({"cli": cli, "path": path})
def hermes_skill(name, text):
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S); fm, body = m.group(1), m.group(2)
    desc = re.search(r"description:\s*(.*)", fm).group(1).strip()
    body = body.replace("$ARGUMENTS", "the text the user typed after the command")
    return f"---\nname: {name}\ndescription: {desc}\n---\n\nWhen the user invokes /{name}, do the following.\n\n{body}"
for f in sorted(glob.glob(f"{SRC}/*.md")):
    name = os.path.basename(f)[:-3]; text = open(f).read(); T = targets()
    for cli, dirs in T.items():
        for d in dirs: put(f"{d}/{name}.md", text, cli)
    if name not in HERMES_SKIP: put(f"{HERE}/generated/hermes-skills/{name}/SKILL.md", hermes_skill(name, text), "hermes-local")
# hermes: make the generated skills dir visible (config.yaml backed up once)
cfg = f"{HOME}/.hermes/profiles/ailocal/config.yaml"; line = f"    - {HERE}/generated/hermes-skills   # M17 D4: shared slash commands as skills"
s = open(cfg).read()
if line not in s:
    if not DRY:
        if not os.path.exists(cfg + ".before_m17d4"): shutil.copy2(cfg, cfg + ".before_m17d4")
        open(cfg, "w").write(s.replace("    - ~/.agents/skills   # A2a: shared local-agent skills (read-only use)", "    - ~/.agents/skills   # A2a: shared local-agent skills (read-only use)\n" + line, 1))
    manifest.append({"cli": "hermes-local", "path": cfg + " (skills.external_dirs += generated/hermes-skills)"})
if not DRY: json.dump(manifest, open(f"{HERE}/sync_manifest.json", "w"), indent=1)
print(f"{'would write' if DRY else 'wrote'} {len(manifest)} entries"); print("\n".join(sorted({m['path'].rsplit('/', 1)[0] for m in manifest}))[:1500])
