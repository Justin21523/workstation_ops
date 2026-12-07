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
    """Parse a SHA256SUMS file. Returns dict {basename: expected_hash} or None on error."""
    entries = {}
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n\r")
                if not line.strip():
                    continue
                parts = line.split(None, 1)
                if len(parts) != 2:
                    continue
                expected_hash = parts[0]
                fname = parts[1]
                if fname.startswith("*"):
                    fname = fname[1:]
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
    """Verify files in a group against its SHA256SUMS.
    Returns (all_ok, list_of_failure_msgs). all_ok is None if sha_file is None."""
    if sha_file is None:
        return None, []

    expected = parse_sha256sums_file(os.path.join(dirpath, sha_file))
    if expected is None:
        return False, ["cannot read SHA256SUMS file"]

    failures = []
    group_set = set(group_files)

    for fname in group_files:
        if fname == sha_file:
            continue
        if fname not in expected:
            failures.append(f"{fname}: not listed in SHA256SUMS")
            continue
        actual = compute_sha256(os.path.join(dirpath, fname))
        if actual is None:
            failures.append(f"{fname}: cannot read file")
        elif actual != expected[fname]:
            failures.append(f"{fname}: hash mismatch")

    for fname in expected:
        if fname not in group_set:
            failures.append(f"{fname}: listed in SHA256SUMS but file missing")

    return len(failures) == 0, failures


def scan_directory(path, pattern):
    """Scan a directory for top-level files.
    Returns (all_files, conforming_groups_dict, non_conforming_list)."""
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
            prefix = m.group(1)
            date = m.group(2)
            time = m.group(3)
            group_key = f"{prefix}_{date}_{time}_"
            conforming.setdefault(group_key, []).append(fname)
        else:
            non_conforming.append(fname)

    return files, conforming, non_conforming


def load_known(path):
    """Load known_incomplete.json. Returns dict {prefix: reason} or empty dict.
    Exits with code 2 if file exists but is malformed."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, PermissionError):
        print(f"Error: cannot read known file: {path}", file=sys.stderr)
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"Error: invalid JSON in known file: {path}: {e}", file=sys.stderr)
        sys.exit(2)

    if not isinstance(data, dict) or "entries" not in data:
        print(f"Error: known file missing 'entries' key: {path}", file=sys.stderr)
        sys.exit(2)

    entries = data["entries"]
    if not isinstance(entries, list):
        print(f"Error: 'entries' is not a list in: {path}", file=sys.stderr)
        sys.exit(2)

    known = {}
    for entry in entries:
        if not isinstance(entry, dict) or "prefix" not in entry:
            print(f"Error: invalid entry in known file: {path}", file=sys.stderr)
            sys.exit(2)
        prefix = entry["prefix"]
        reason = entry.get("reason", "")
        known[prefix] = reason

    return known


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
    parser.add_argument("--known", default=None,
                        help="Path to known_incomplete.json (default: alongside tool.py)")
    parser.add_argument("--json", action="store_true",
                        help="Output results as JSON")
    parser.add_argument("--quiet", action="store_true",
                        help="Only output FAIL and KNOWN groups, omit OK details")
    parser.add_argument("--verbose", action="store_true",
                        help="List non-conforming filenames individually")

    args = parser.parse_args()

    # Determine known file default path (same directory as this script)
    if args.known is None:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        known_path = os.path.join(script_dir, "known_incomplete.json")
    else:
        known_path = args.known

    # Validate source and mirror paths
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

    # Load known list
    known = load_known(known_path)

    # Scan both directories
    src_files, src_groups, src_nonconf = scan_directory(args.source, pattern)
    mir_files, mir_groups, mir_nonconf = scan_directory(args.mirror, pattern)

    # Collect all group keys (union of both sides)
    all_keys = sorted(set(list(src_groups.keys()) + list(mir_groups.keys())))

    # Determine status for each group
    results = []  # list of (prefix, status, note)
    counts = {"OK": 0, "OK_MIRROR_ONLY": 0, "KNOWN": 0, "FAIL": 0}

    for key in all_keys:
        in_src = key in src_groups
        in_mir = key in mir_groups
        is_known = key in known
        known_reason = known.get(key, "")

        status = None
        note = ""

        if in_mir and not in_src:
            # Only in mirror
            mir_sha = find_sha_file(mir_groups[key])
            if mir_sha is not None:
                ok, fails = verify_group(args.mirror, mir_groups[key], mir_sha)
                if ok:
                    status = "OK_MIRROR_ONLY"
                    note = "only in mirror, verified"
                else:
                    status = "FAIL"
                    note = "only in mirror, checksum mismatch"
            else:
                status = "FAIL"
                note = "only in mirror, missing SHA256SUMS"

        elif in_src and not in_mir:
            # Only in source
            status = "FAIL"
            note = "only in source"

        else:
            # Both sides exist
            src_sha = find_sha_file(src_groups[key])
            mir_sha = find_sha_file(mir_groups[key])

            if src_sha is None or mir_sha is None:
                status = "FAIL"
                note = "missing SHA256SUMS"
            else:
                src_ok, src_fails = verify_group(args.source, src_groups[key], src_sha)
                mir_ok, mir_fails = verify_group(args.mirror, mir_groups[key], mir_sha)

                if not src_ok or not mir_ok:
                    status = "FAIL"
                    note = "checksum mismatch"
                elif len(src_groups[key]) != len(mir_groups[key]):
                    status = "FAIL"
                    note = "file count mismatch"
                else:
                    status = "OK"
                    note = "verified"

        # Apply known exemption: if status is FAIL and prefix is in known list -> KNOWN
        if status == "FAIL" and is_known:
            status = "KNOWN"
            note = f"known: {known_reason}"

        counts[status] += 1
        results.append((key, status, note))

    # Output
    if args.json:
        result = {
            "source": args.source,
            "mirror": args.mirror,
            "source_files": len(src_files),
            "mirror_files": len(mir_files),
            "source_conforming": sum(len(v) for v in src_groups.values()),
            "mirror_conforming": sum(len(v) for v in mir_groups.values()),
            "source_non_conforming": len(src_nonconf),
            "mirror_non_conforming": len(mir_nonconf),
            "source_groups": len(src_groups),
            "mirror_groups": len(mir_groups),
            "groups": [
                {"prefix": k, "status": s, "note": n}
                for k, s, n in results
            ],
            "summary": counts,
        }
        print(json.dumps(result, indent=2))
    else:
        # HEADER
        print("=== HEADER ===")
        print(f"Source: {args.source}")
        print(f"  Top-level files: {len(src_files)}")
        print(f"  Conforming: {sum(len(v) for v in src_groups.values())}")
        print(f"  Non-conforming: {len(src_nonconf)}")
        print(f"  Groups: {len(src_groups)}")
        print(f"Mirror: {args.mirror}")
        print(f"  Top-level files: {len(mir_files)}")
        print(f"  Conforming: {sum(len(v) for v in mir_groups.values())}")
        print(f"  Non-conforming: {len(mir_nonconf)}")
        print(f"  Groups: {len(mir_groups)}")
        print()

        # PER-GROUP STATUS
        print("=== PER-GROUP STATUS ===")
        for key, status, note in results:
            if args.quiet and status in ("OK", "OK_MIRROR_ONLY"):
                continue
            print(f"{key}  {status}  {note}")
        print()

        # NON-CONFORMING
        print("=== NON-CONFORMING ===")
        print(f"Source: {len(src_nonconf)} files")
        print(f"Mirror: {len(mir_nonconf)} files")
        if args.verbose:
            for f in src_nonconf:
                print(f"  [src] {f}")
            for f in mir_nonconf:
                print(f"  [mir] {f}")
        print()

        # SUMMARY (last line, fixed format)
        print(f"SUMMARY OK={counts['OK']} OK_MIRROR_ONLY={counts['OK_MIRROR_ONLY']} KNOWN={counts['KNOWN']} FAIL={counts['FAIL']}")

    sys.exit(0)


if __name__ == "__main__":
    main()
