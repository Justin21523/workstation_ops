"""Section 7: baseline commit of the older uncommitted work, then one commit per H3 patch. Working tree is never written.
usage: commit.py            dry run (builds the commits but moves no ref)
       commit.py --apply"""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, pathlib
R = pathlib.Path("/mnt/c/ai_projects/minimax-h3-comfyui")
P = pathlib.Path("/mnt/c/ai_tools/agent/h3-patches")
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b3")
ORDER = ["h3_3b_v31", "h3_3b_link", "h3_3b_tests", "h3_3b2_v32", "h3_3b2_fix1", "h3_3b2_fix2", "h3_3b2_fix3",
         "h3_3b3_v33", "h3_3b3_fix1", "h3_3b3_fix2"]
EXCLUDE = re.compile(r"\.bak|^docs/2026-10-13-|\.(db|sqlite3?|mp4|wav|png|jpg)$|(^|/)\.env")
TRAILER = "\n\nCo-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"


def git(*args, env=None, data=None, cwd=R):
    done = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=cwd, env={**os.environ, **(env or {})}, input=data, capture_output=True)
    if done.returncode:
        sys.exit(f"git {' '.join(args)}: {done.stderr.decode()[-600:]}")
    return done.stdout.decode()


def listed():
    return sorted(f for f in git("ls-files", "-z", "-m", "-o", "--exclude-standard").split("\0") if f)


def tree_hash():
    files = sorted(f for f in git("ls-files", "-z", "-c", "-o", "--exclude-standard").split("\0") if f and (R / f).is_file())
    return {f: hashlib.sha256((R / f).read_bytes()).hexdigest() for f in files}


assert git("rev-parse", "--abbrev-ref", "HEAD").strip() == "ws/patches"
assert not git("diff", "--cached", "--name-only").strip(), "index is not empty"
before = tree_hash()
changed = listed()
excluded = [f for f in changed if EXCLUDE.search(f)]
files = [f for f in changed if f not in excluded]
new_by_patch, touched = set(), set()
for name in ORDER:
    manifest = json.loads((P / name / "manifest.json").read_text())
    new_by_patch |= set(manifest["new_files"])
    touched |= set(re.findall(r"^diff --git a/(\S+)", (P / name / "change.patch").read_text(), re.M))

tmp = pathlib.Path(tempfile.mkdtemp(prefix="h3commit_"))
for f in touched:
    if (R / f).is_file():
        (tmp / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(R / f, tmp / f)
for name in reversed(ORDER):  # peel the patches off a copy to recover the pre-patch content
    done = subprocess.run(["patch", "-R", "-p1", "--quiet", "--no-backup-if-mismatch", "-i", str(P / name / "change.patch")], cwd=tmp, capture_output=True, text=True)
    assert done.returncode == 0, (name, done.stdout, done.stderr)

env = {"GIT_INDEX_FILE": str(tmp.parent / (tmp.name + ".index"))}
head = git("rev-parse", "HEAD").strip()
git("read-tree", head, env=env)
baseline_files = []
for f in files:
    if f in new_by_patch:
        continue
    source = tmp / f if f in touched else R / f
    if not source.exists():
        if (R / f).exists():
            sys.exit(f"baseline content missing for {f}")
        git("update-index", "--force-remove", f, env=env)
    else:
        mode = "100755" if os.access(R / f, os.X_OK) else "100644"
        blob = git("hash-object", "-w", "--path", f, str(source)).strip()
        git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{f}", env=env)
    baseline_files.append(f)


def commit(parent, message):
    tree = git("write-tree", env=env).strip()
    return git("commit-tree", tree, "-p", parent, "-m", message + TRAILER).strip()


last = commit(head, "baseline: pre-existing uncommitted work snapshot")
baseline_files = git("diff", "--name-only", head, last).split("\n")[:-1]
made = [("baseline", last, len(baseline_files))]
for name in ORDER:
    git("apply", "--cached", "--whitespace=nowarn", str(P / name / "change.patch"), env=env)
    summary = (P / name / "SUMMARY.txt").read_text().strip()
    last = commit(last, f"h3-patch {name}: {summary.splitlines()[0][:150]}\n\n{summary}")
    made.append((name, last, len(git("diff", "--name-only", f"{last}~1", last).split("\n")) - 1))

# the final commit must equal the working tree for everything that is meant to be tracked
check = {"GIT_INDEX_FILE": str(tmp.parent / (tmp.name + ".check"))}
git("read-tree", head, env=check)
git("add", "-A", "--", *files, env=check)
want = git("write-tree", env=check).strip()
got = git("rev-parse", f"{last}^{{tree}}").strip()
assert want == got, f"tree mismatch: {git('diff', '--stat', want, got)}"
print("final tree == working tree:", got)
for name, sha, count in made:
    print(f"  {sha[:8]} {name} ({count} files)")
print("excluded:", excluded)
if "--apply" in sys.argv:
    git("tag", "h3-3b3-precommit-head", head)
    snapshot = git("commit-tree", want, "-p", head, "-m", "snapshot of the working tree before the H3-3b3 commits" + TRAILER).strip()
    git("tag", "h3-3b3-precommit-worktree", snapshot)
    git("update-ref", "refs/heads/ws/patches", last, head)
    git("reset", "-q")  # index only; the working tree is untouched
    assert tree_hash() == before, "working tree changed"
    print("applied; working tree hashes identical:", len(before), "files")
    print(git("status", "--porcelain"))
(W / "evidence/commit.json").write_text(json.dumps({"head_before": head, "commits": made, "baseline_files": baseline_files,
                                                   "excluded": excluded, "applied": "--apply" in sys.argv}, indent=1))
