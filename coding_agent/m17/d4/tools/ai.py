#!/usr/bin/env python3
"""ai <cli> [--engine fast|iq3s|q6] [--project DIR] [--no-record] [--detach] [--prompt-file FILE]
Unified entry for the local coding CLIs.  Starts the CLI inside a tmux session ai-<cli>-<ts> (recorded with asciinema unless --no-record)
and prints the read-only attach command.  Without <cli>, the first-ranked CLI from ranking.json is used.  Engine switches go through engine-switch
(refused while H3 / ComfyUI / gpu-lease is busy)."""
import argparse, json, os, shlex, subprocess, sys, time
HERE = os.path.dirname(os.path.realpath(__file__))
CLIS = {"opencode1": ["opencode"], "opencode2": ["opencode2"], "pi-local": ["pi-local"], "pi-next": ["pi-next"], "omp-local": ["omp-local"], "hermes-local": ["hermes-local"], "claude-local": ["claude-local"]}
ALIAS = {"opencode": "opencode1", "pi": "pi-local", "omp": "omp-local", "hermes": "hermes-local", "claude": "claude-local"}
PROMPT_ARG = {"claude-local": lambda t: [t], "pi-local": lambda t: [t], "pi-next": lambda t: [t], "opencode1": lambda t: ["--prompt", t], "opencode2": lambda t: ["--prompt", t]}
WITNESS = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/witness"

def die(msg, code=2): print(f"ai: {msg}", file=sys.stderr); sys.exit(code)

def main():
    ap = argparse.ArgumentParser(prog="ai", description=__doc__.split("\n")[0]); ap.add_argument("cli", nargs="?")
    ap.add_argument("--engine", choices=["fast", "iq3s", "q6"]); ap.add_argument("--project", default=os.getcwd()); ap.add_argument("--no-record", action="store_true")
    ap.add_argument("--detach", action="store_true", help="do not attach even when run from a terminal"); ap.add_argument("--prompt-file"); a = ap.parse_args()
    cli = a.cli
    if not cli:
        try: cli = json.load(open(f"{HERE}/ranking.json"))["first"]
        except Exception: die("no CLI given and ranking.json is unreadable")
        print(f"ai: no CLI given, using first-ranked: {cli}")
    cli = ALIAS.get(cli, cli)
    if cli not in CLIS: die(f"unknown CLI '{cli}'. Choose: {', '.join(CLIS)}")
    proj = os.path.realpath(a.project)
    if not os.path.isdir(proj): die(f"project directory not found: {proj}")
    if a.engine:
        r = subprocess.run([f"{HERE}/engine-switch", a.engine]); 
        if r.returncode: die(f"engine switch to '{a.engine}' refused or failed (see above); nothing was started.", r.returncode)
    cmd = list(CLIS[cli])
    if a.prompt_file:
        if cli not in PROMPT_ARG: die(f"{cli} cannot take an initial prompt file")
        cmd += PROMPT_ARG[cli](open(a.prompt_file).read())
    ts = time.strftime("%Y%m%d_%H%M%S"); ses = f"ai-{cli}-{ts}"; cast = f"{WITNESS}/ai_{cli}_{ts}.cast"
    inner = " ".join(shlex.quote(c) for c in cmd)
    if not a.no_record:
        os.makedirs(WITNESS, exist_ok=True)
        inner = f"asciinema rec --overwrite -q -c {shlex.quote(inner)} {shlex.quote(cast)}"
    r = subprocess.run(["tmux", "new-session", "-d", "-s", ses, "-c", proj, "-x", "200", "-y", "50", "-e", f"AI_SESSION={ses}", "-e", f"MCP_PROFILE={os.environ.get('MCP_PROFILE', 'interactive')}", inner])
    if r.returncode: die("tmux could not start the session")
    print(f"Started {cli} in tmux session {ses}  (project: {proj})")
    print(f"Watch read-only:   tmux attach -r -t {ses}")
    print(f"Attach to type:    tmux attach -t {ses}")
    print(f"Recording:         {'off (--no-record)' if a.no_record else cast}")
    if sys.stdout.isatty() and not a.detach: os.execvp("tmux", ["tmux", "attach", "-t", ses])
main()
