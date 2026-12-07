#!/usr/bin/env python3
"""rehearsal-audit5: Read-only backup audit tool for flat backup naming convention."""

import argparse
import hashlib
import json
import os
import re
import sys

DEFAULT_DIRS = ["/home/justin/Downloads", "/mnt/backup6tb/downloads_mirror"]
DEFAULT_PATTERN = r"^(.+?)_(\d{8})_(\d{6})_(.*)$"


def parse_args():
    parser = argparse.ArgumentParser(
        prog="rehearsal-audit5",
        description="Read-only backup audit: verify SHA256SUMS for flat backup groups.",
    )
    parser.add_argument(
        "--dir", action="append", default=None,
        help="Directory to audit (repeatable). Default: /home/justin/Downloads, /mnt/backup6tb/downloads_mirror",
    )
    parser.add_argument(
        "--pattern", default=DEFAULT_PATTERN,
        help="Regex for backup file naming (default: <prefix>_YYYYMMDD_HHMMSS_<name>)",
    )
    parser.add_argument("--json", action="store_true", help="Output in JSON format")
    parser.add_argument("--quiet", action="store_true", help="Only output problematic groups")
    return parser.parse_args()


def sha256_file(filepath):
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(1 << 16)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def main():
    args = parse_args()
    dirs = args.dir if args.dir else DEFAULT_DIRS

    # Compile pattern
    try:
        pattern = re.compile(args.pattern)
    except re.error as exc:
        print(f"ERROR: Invalid regex pattern: {exc}", file=sys.stderr)
        sys.exit(2)

    # Validate all directories upfront
    for d in dirs:
        if not os.path.isdir(d):
            print(f"ERROR: Directory not found or not accessible: {d}", file=sys.stderr)
            sys.exit(2)
        if not os.access(d, os.R_OK):
            print(f"ERROR: Permission denied: {d}", file=sys.stderr)
            sys.exit(2)

    all_problems = []   # (type, dir, group_id, file_count, failed_list)
    all_groups = []     # (dir, group_id, file_count, status, failed_list)

    for d in dirs:
        try:
            entries = os.listdir(d)
        except PermissionError:
            print(f"ERROR: Permission denied: {d}", file=sys.stderr)
            sys.exit(2)
        except OSError as exc:
            print(f"ERROR: Cannot access {d}: {exc}", file=sys.stderr)
            sys.exit(2)

        # Group files by group_id = <prefix>_<YYYYMMDD>_<HHMMSS>_
        groups = {}
        for fname in entries:
            fpath = os.path.join(d, fname)
            if not os.path.isfile(fpath):
                continue
            m = pattern.match(fname)
            if m:
                group_id = f"{m.group(1)}_{m.group(2)}_{m.group(3)}_"
                groups.setdefault(group_id, []).append(fname)

        # Process each group
        for group_id in sorted(groups):
            files = groups[group_id]
            file_count = len(files)

            # Look for SHA256SUMS file: <group_id>SHA256SUMS.txt
            sha256sums_name = group_id + "SHA256SUMS.txt"
            sha256sums_path = os.path.join(d, sha256sums_name)

            if not os.path.isfile(sha256sums_path):
                all_problems.append(("MISSING_SHA256SUMS", d, group_id, file_count, []))
                all_groups.append((d, group_id, file_count, "MISSING_SHA256SUMS", []))
                continue

            # Validate checksums
            failed_files = []
            try:
                with open(sha256sums_path, "r", encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        line = line.rstrip("\n\r")
                        if not line.strip():
                            continue
                        # Standard sha256sum format: "<hash>  <filename>" or "<hash> *<filename>"
                        parts = line.split(None, 1)
                        if len(parts) != 2:
                            continue
                        expected_hash = parts[0]
                        filename = parts[1].lstrip(" *")
                        # Resolve relative to the scanned directory
                        file_path = os.path.join(d, filename)

                        if not os.path.isfile(file_path):
                            failed_files.append(filename)
                            continue

                        try:
                            actual_hash = sha256_file(file_path)
                        except (PermissionError, OSError):
                            failed_files.append(filename)
                            continue

                        if actual_hash != expected_hash:
                            failed_files.append(filename)
            except (PermissionError, OSError) as exc:
                all_problems.append(("CHECKSUM_FAIL", d, group_id, file_count, [f"ERROR: {exc}"]))
                all_groups.append((d, group_id, file_count, "CHECKSUM_FAIL", [f"ERROR: {exc}"]))
                continue

            if failed_files:
                all_problems.append(("CHECKSUM_FAIL", d, group_id, file_count, failed_files))
                all_groups.append((d, group_id, file_count, "CHECKSUM_FAIL", failed_files))
            else:
                all_groups.append((d, group_id, file_count, "OK", []))

    # Exit code
    has_problems = len(all_problems) > 0
    exit_code = 1 if has_problems else 0

    # Output
    if args.json:
        result = {
            "scanned": dirs,
            "problems": [
                {
                    "type": p[0],
                    "dir": p[1],
                    "group": p[2],
                    "files": p[3],
                    "failed": p[4],
                }
                for p in all_problems
            ],
            "summary": {
                "total_groups": len(all_groups),
                "ok": sum(1 for g in all_groups if g[3] == "OK"),
                "missing_sha256sums": sum(1 for g in all_groups if g[3] == "MISSING_SHA256SUMS"),
                "checksum_fail": sum(1 for g in all_groups if g[3] == "CHECKSUM_FAIL"),
            },
        }
        print(json.dumps(result, indent=2))
    else:
        if not args.quiet:
            print("=== rehearsal-audit5 ===")
            for d in dirs:
                print(f"Scanned: {d}")
            print()

        if all_problems:
            print("--- PROBLEMS ---")
            for ptype, d, group_id, file_count, failed in all_problems:
                if ptype == "MISSING_SHA256SUMS":
                    print(f"[MISSING_SHA256SUMS] {group_id}  (dir: {d}, files: {file_count})")
                else:
                    failed_str = ", ".join(failed)
                    print(f"[CHECKSUM_FAIL] {group_id}  (dir: {d}, failed: {failed_str})")
            print()

        print("--- SUMMARY ---")
        print(f"Total groups scanned: {len(all_groups)}")
        if not args.quiet:
            print(f"Groups OK: {sum(1 for g in all_groups if g[3] == 'OK')}")
        print(f"Groups MISSING_SHA256SUMS: {sum(1 for g in all_groups if g[3] == 'MISSING_SHA256SUMS')}")
        print(f"Groups CHECKSUM_FAIL: {sum(1 for g in all_groups if g[3] == 'CHECKSUM_FAIL')}")

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
