#!/usr/bin/env python3
"""backup-audit: scan and compare flat backup directories with SHA256 verification."""

import argparse
import hashlib
import json
import os
import re
import sys


def compute_sha256(filepath):
    """Compute SHA256 hex digest of a file. Returns None on read error."""
    h = hashlib.sha256()
    try:
        with open(filepath, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                h.update(chunk)
    except (OSError, PermissionError):
        return None
    return h.hexdigest()


def parse_sha256sums_file(filepath):
    """Parse a SHA256SUMS file. Returns dict {basename: expected_hash} or None."""
    entries = {}
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n\r")
                if not line.strip():
                    continue
                # Format: "<hash>  <filename>" or "<hash> *<filename>"
                parts = line.split(None, 1)
                if len(parts) != 2:
                    continue
                expected_hash = parts[0]
                fname = parts[1]
                if fname.startswith("*"):
                    fname = fname[1:]
                # Normalise to basename
                fname = os.path.basename(fname)
                entries[fname] = expected_hash
    except (OSError, PermissionError):
        return None
    return entries


def find_sha_file(group_files):
    """Return the SHA256SUMS filename in a group, or None."""
    for f in group_files:
        if "SHA256SUMS" in f:
            return f
    return None


def verify_group(dirpath, group_files, sha_file):
    """Verify files against SHA256SUMS. Returns (all_ok, list_of_failure_msgs)."""
    if sha_file is None:
        return None, []

    expected = parse_sha256sums_file(os.path.join(dirpath, sha_file))
    if expected is None:
        return False, ["cannot read SHA256SUMS file"]

    failures = []
    for fname in group_files:
        if fname == sha_file:
            continue  # skip the checksum file itself
        if fname not in expected:
            failures.append(f"{fname}: not listed in SHA256SUMS")
            continue
        actual = compute_sha256(os.path.join(dirpath, fname))
        if actual is None:
            failures.append(f"{fname}: cannot read file")
        elif actual != expected[fname]:
            failures.append(f"{fname}: hash mismatch")

    # Also check for entries in SHA256SUMS that are missing from the group
    group_set = set(group_files)
    for fname in expected:
        if fname not in group_set:
            failures.append(f"{fname}: listed in SHA256SUMS but file missing")

    return len(failures) == 0, failures


def scan_directory(path, pattern):
    """Scan a directory. Returns (all_files, conforming_groups, non_conforming)."""
    try:
        entries = os.listdir(path)
    except PermissionError:
        print(f"Error: cannot read directory: {path}", file=sys.stderr)
        sys.exit(1)
    except OSError as e:
        print(f"Error: cannot read directory: {path}: {e}", file=sys.stderr)
        sys.exit(1)

    files = []
    for entry in entries:
        full = os.path.join(path, entry)
        if os.path.isfile(full):
            files.append(entry)

    conforming = {}
    non_conforming = []

    for fname in files:
        m = pattern.match(fname)
        if m:
            prefix, date, time, name = m.group(1), m.group(2), m.group(3), m.group(4)
            group_key = f"{prefix}_{date}_{time}_"
            conforming.setdefault(group_key, []).append(fname)
        else:
            non_conforming.append(fname)

    return files, conforming, non_conforming


def main():
    parser = argparse.ArgumentParser(
        prog="backup-audit",
        description="Audit flat backup directories for naming conformance, "
                    "mirror discrepancies, and SHA256SUMS completeness.",
    )
    parser.add_argument("--source", default="/home/justin/Downloads",
                        help="Source directory (default: %(default)s)")
    parser.add_argument("--mirror", default="/mnt/backup6tb/downloads_mirror",
                        help="Mirror backup directory (default: %(default)s)")
    parser.add_argument("--pattern", default=r"^(.+?)_(\d{8})_(\d{6})_(.+)$",
                        help="Regex for backup file naming (default: %(default)s)")
    parser.add_argument("--json", action="store_true",
                        help="Output results as JSON")
    parser.add_argument("--quiet", action="store_true",
                        help="Only output issues; omit summary counts")

    args = parser.parse_args()

    # Validate paths
    for label, path in [("--source", args.source), ("--mirror", args.mirror)]:
        if not os.path.exists(path):
            print(f"Error: {label} path does not exist: {path}", file=sys.stderr)
            sys.exit(1)
        if not os.path.isdir(path):
            print(f"Error: {label} path is not a directory: {path}", file=sys.stderr)
            sys.exit(1)
        if not os.access(path, os.R_OK):
            print(f"Error: {label} path is not readable: {path}", file=sys.stderr)
            sys.exit(1)

    # Compile pattern
    try:
        pattern = re.compile(args.pattern)
    except re.error as e:
        print(f"Error: invalid regex pattern: {e}", file=sys.stderr)
        sys.exit(2)

    # Scan both directories
    src_files, src_groups, src_nonconf = scan_directory(args.source, pattern)
    mir_files, mir_groups, mir_nonconf = scan_directory(args.mirror, pattern)

    # Collect all group keys
    all_keys = sorted(set(list(src_groups.keys()) + list(mir_groups.keys())))

    # Determine discrepancies
    discrepancies = []
    for key in all_keys:
        in_src = key in src_groups
        in_mir = key in mir_groups
        if in_src
