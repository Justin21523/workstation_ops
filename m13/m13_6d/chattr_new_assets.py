#!/usr/bin/python3
"""m13-chattr-new-assets (root, daily): chattr +i on protected asset files that are older than 1 day and not yet locked.
Regular files only (symlinks are skipped); already immutable files are left alone.   Usage: [--dry-run]"""
import array
import fcntl
import os
import stat
import subprocess
import sys
import time

M = "/mnt/c/ai_projects/workstation_ops/m13/m13_4c/evidence"
LOG, LIST = f"{M}/chattr_new_assets.log", f"{M}/chattr_new_files.nul"
WEIGHTS = (".pth", ".pt", ".index", ".onnx")
# (tree, suffixes or None for every file)
TREES = [("/mnt/c/ai_models/diffusion/lora", None), ("/mnt/c/ai_models/diffusion/intrinsic_loras", None),
         ("/mnt/c/ai_models/audio/elio/rvc", None), ("/mnt/c/ai_tools/RVC/assets", WEIGHTS), ("/mnt/c/ai_tools/RVC/logs", WEIGHTS),
         ("/mnt/c/ai_projects/minimax-h3-comfyui/benchmarks/p12", None)]
# M13-6d: RVC training-dataset slices (preprocessed wavs) are part of the protected voice assets; features (.npy), logs and
# tensorboard events are regenerable intermediates and stay unlocked on purpose.  (tree, suffixes, required directory name)
DATASET_SLICES = [("/mnt/c/ai_tools/RVC/logs", (".wav",), ("0_gt_wavs", "1_16k_wavs"))]
UNFINISHED = (".part", ".partial", ".tmp", ".incomplete", ".aria2", ".crdownload")
FS_IOC_GETFLAGS, FS_IMMUTABLE_FL = 0x80086601, 0x10


def immutable(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        flags = array.array("i", [0])
        fcntl.ioctl(fd, FS_IOC_GETFLAGS, flags, True)
        return bool(flags[0] & FS_IMMUTABLE_FL)
    finally:
        os.close(fd)


def candidates():
    old = time.time() - 86400
    for tree, suffixes in TREES:
        if not os.path.isdir(tree) or os.path.islink(tree):
            continue
        for directory, _subdirs, files in os.walk(tree, followlinks=False):
            for name in files:
                path = os.path.join(directory, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode) or st.st_mtime > old or name.endswith(UNFINISHED):
                    continue
                if suffixes and not name.endswith(suffixes):
                    continue
                yield path


def dataset_candidates():
    old = time.time() - 86400
    for tree, suffixes, dirs in DATASET_SLICES:
        if not os.path.isdir(tree) or os.path.islink(tree):
            continue
        for directory, _subdirs, files in os.walk(tree, followlinks=False):
            if os.path.basename(directory) not in dirs:
                continue
            for name in files:
                path = os.path.join(directory, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode) and st.st_mtime <= old and name.endswith(suffixes) and not name.endswith(UNFINISHED):
                    yield path


def main():
    dry = "--dry-run" in sys.argv[1:]
    seen, new, errors = 0, [], 0
    for path in list(candidates()) + list(dataset_candidates()):
        seen += 1
        try:
            if not immutable(path):
                new.append(path)
        except OSError as exc:
            errors += 1
            print(f"cannot read flags: {path}: {exc}")
    locked = []
    if not dry:
        for path in new:
            done = subprocess.run(["/usr/bin/chattr", "+i", "--", path], capture_output=True, text=True)
            if done.returncode:
                errors += 1
                print(f"chattr failed: {path}: {done.stderr.strip()}")
            else:
                locked.append(path)
        if locked:
            with open(LIST, "ab") as f:
                f.write(b"".join(os.fsencode(p) + b"\0" for p in locked))
    lines = [f"{time.strftime('%F %T')} {'dry-run ' if dry else ''}checked {seen} files older than 1 day; "
             f"{'would lock' if dry else 'locked'} {len(new) if dry else len(locked)}; errors {errors}"]
    lines += [f"  {p}" for p in (new if dry else locked)[:200]]
    text = "\n".join(lines)
    print(text)
    if not dry:
        with open(LOG, "a") as f:
            f.write(text + "\n")
        os.chmod(LOG, 0o644)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
