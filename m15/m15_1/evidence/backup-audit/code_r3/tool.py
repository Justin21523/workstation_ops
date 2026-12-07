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
    """Verify files against SHA256SUMS. Returns (all_ok, list_of_failure_msgs)."""
    if sha_file is None:
        return None, []

    expected = parse_sha256sums_file(os.path.join(dirpath, sha_file))
    if expected is None:
        return False, ["cannot read SHA256SUMS file"]

    failures = []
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
        if in_src and not in_mir:
            discrepancies.append((key, "ONLY_IN_SOURCE", len(src_groups[key]), 0))
        elif in_mir and not in_src:
            discrepancies.append((key, "ONLY_IN_MIRROR", 0, len(mir_groups[key])))
        elif in_src and in_mir:
            if len(src_groups[key]) != len(mir_groups[key]):
                discrepancies.append((key, "COUNT_MISMATCH",
                                      len(src_groups[key]), len(mir_groups[key])))

    # SHA256SUMS missing: groups on both sides but missing SHA256SUMS file
    sha_missing = []
    for key in all_keys:
        if key in src_groups and key in mir_groups:
            src_sha = find_sha_file(src_groups[key])
            mir_sha = find_sha_file(mir_groups[key])
            if src_sha is None or mir_sha is None:
                sha_missing.append(key)

    # SHA256 verification: actually compute hashes for groups that have SHA256SUMS
    sha_failures = []
    for key in all_keys:
        if key in src_groups and key in mir_groups:
            src_sha = find_sha_file(src_groups[key])
            mir_sha = find_sha_file(mir_groups[key])
            if src_sha is not None:
                ok, fails = verify_group(args.source, src_groups[key], src_sha)
                if ok is False:
                    sha_failures.append((key, "SOURCE", fails))
            if mir_sha is not None:
                ok, fails = verify_group(args.mirror, mir_groups[key], mir_sha)
                if ok is False:
                    sha_failures.append((key, "MIRROR", fails))

    # Build per-group info for table
    group_info = []
    for key in all_keys:
        src_count = len(src_groups[key]) if key in src_groups else 0
        mir_count = len(mir_groups[key]) if key in mir_groups else 0
        src_sha = find_sha_file(src_groups[key]) if key in src_groups else None
        mir_sha = find_sha_file(mir_groups[key]) if key in mir_groups else None

        if src_sha is not None and mir_sha is not None:
            sha_status = "OK"
        elif src_sha is not None and mir_sha is None:
            sha_status = "MIR_MISSING"
        elif src_sha is None and mir_sha is not None:
            sha_status = "SRC_MISSING"
        else:
            sha_status = "MISSING"

        # Verification status
        if sha_status == "MISSING":
            verify_status = "N/A"
        else:
            has_fail = any(k == key for k, _, _ in sha_failures)
            verify_status = "FAIL" if has_fail else "OK"

        group_info.append((key, src_count, mir_count, sha_status, verify_status))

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
                {"key": k, "src_count": sc, "mir_count": mc,
                 "sha_status": ss, "verify": vs}
                for k, sc, mc, ss, vs in group_info
            ],
            "discrepancies": [
                {"key": k, "type": t, "src_count": sc, "mir_count": mc}
                for k, t, sc, mc in discrepancies
            ],
            "sha256sums_missing": sha_missing,
            "sha256_failures": [
                {"key": k, "side": s, "failures": f}
                for k, s, f in sha_failures
            ],
        }
        print(json.dumps(result, indent=2))
    else:
        # SUMMARY
        if not args.quiet:
            print("=== SUMMARY ===")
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

        # GROUPS TABLE
        if not args.quiet:
            print("=== GROUPS ===")
            if group_info:
                key_w = max(len(k) for k, _, _, _, _ in group_info)
                key_w = max(key_w, 5)
                header = f"{'GROUP':<{key_w}}  {'SRC':>5}  {'MIR':>5}  {'SHA256SUMS':<12}  {'VERIFY':<6}"
                sep = "-" * len(header)
                print(header)
                print(sep)
                for key, sc, mc, ss, vs in group_info:
                    print(f"{key:<{key_w}}  {sc:>5}  {mc:>5}  {ss:<12}  {vs:<6}")
            else:
                print("(no groups)")
            print()

        # DISCREPANCIES
        print("=== DISCREPANCIES ===")
        if discrepancies:
            for key, dtype, sc, mc in discrepancies:
                print(f"  {key}  {dtype}  (src={sc}, mir={mc})")
        else:
            print("  (none)")
        print()

        # SHA256SUMS MISSING
        print("=== SHA256SUMS MISSING ===")
        if sha_missing:
            for key in sha_missing:
                sc = len(src_groups[key]) if key in src_groups else 0
                mc = len(mir_groups[key]) if key in mir_groups else 0
                print(f"  {key}  (both sides, src={sc}, mir={mc})")
        else:
            print("  (none)")
        print()

        # SHA256 VERIFICATION
        print("=== SHA256 VERIFICATION ===")
        if sha_failures:
            for key, side, fails in sha_failures:
                print(f"  {key} [{side}]:")
                for msg in fails:
                    print(f"    {msg}")
        else:
            print("  (all verified OK)")
        print()

        # NON-CONFORMING
        print("=== NON-CONFORMING ===")
        print(f"  Source: {len(src_nonconf)} files")
        print(f"  Mirror: {len(mir_nonconf)} files")

    sys.exit(0)


if __name__ == "__main__":
    main()
