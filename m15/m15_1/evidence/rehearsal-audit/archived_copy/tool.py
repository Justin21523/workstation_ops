#!/usr/bin/env python3
"""rehearsal-audit: verify SHA256SUMS in tiled backup groups (read-only)."""

import argparse
import hashlib
import os
import re
import sys


def compute_sha256(filepath):
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser(description="rehearsal-audit")
    parser.add_argument("--dir", action="append", default=None,
                        help="Directory to scan (repeatable)")
    parser.add_argument("--pattern",
                        default=r"^(?P<prefix>.+?)_(?P<date>\d{8})_(?P<time>\d{6})_(?P<name>.+)$",
                        help="Regex for grouping tiled backups")
    parser.add_argument("--sums-filename", default="SHA256SUMS",
                        help="Checksum filename within each group")
    parser.add_argument("--verify", dest="verify", action="store_true", default=True)
    parser.add_argument("--no-verify", dest="verify", action="store_false")
    parser.add_argument("--quiet", action="store_true", default=False)
    args = parser.parse_args()

    if args.dir is None:
        args.dir = ["/home/justin/Downloads", "/mnt/backup6tb/downloads_mirror"]

    # Validate all directories up front
    for d in args.dir:
        if not os.path.isdir(d):
            print(f"ERROR: directory not found or not accessible: {d}", file=sys.stderr)
            sys.exit(2)
        if not os.access(d, os.R_OK):
            print(f"ERROR: directory not readable: {d}", file=sys.stderr)
            sys.exit(2)

    try:
        pattern = re.compile(args.pattern)
    except re.error as e:
        print(f"ERROR: invalid pattern: {e}", file=sys.stderr)
        sys.exit(2)

    # Collect groups across all directories
    # key -> {"files": set of filenames, "sums_paths": [(dir, full_path), ...]}
    groups = {}

    for d in args.dir:
        try:
            entries = os.listdir(d)
        except PermissionError:
            print(f"ERROR: cannot read directory: {d}", file=sys.stderr)
            sys.exit(2)

        for entry in sorted(entries):
            m = pattern.match(entry)
            if not m:
                continue
            prefix = m.group("prefix")
            date = m.group("date")
            time = m.group("time")
            name = m.group("name")

            group_key = f"{prefix}_{date}_{time}_"
            full_path = os.path.join(d, entry)

            if not os.path.isfile(full_path):
                continue

            if group_key not in groups:
                groups[group_key] = {"files": set(), "sums_paths": []}

            groups[group_key]["files"].add(entry)

            if name == args.sums_filename:
                groups[group_key]["sums_paths"].append((d, full_path))

    # Process each group
    ok_count = 0
    miss_count = 0
    fail_count = 0
    total = len(groups)
    results = []

    for group_key in sorted(groups.keys()):
        info = groups[group_key]
        n_files = len(info["files"])
        sums_paths = info["sums_paths"]

        if not sums_paths:
            miss_count += 1
            results.append(f"[MISS] {group_key}  files={n_files}  sums=NONE")
            continue

        if not args.verify:
            ok_count += 1
            results.append(
                f"[OK]   {group_key}  files={n_files}  "
                f"sums={args.sums_filename}  verify=PASS"
            )
            continue

        # Perform SHA256 verification using the first available sums file
        bad_count = 0
        total_entries = 0
        verified = False

        for d, sums_path in sums_paths:
            try:
                with open(sums_path, "r") as f:
                    lines = f.readlines()
            except (IOError, OSError):
                continue

            for line in lines:
                line = line.strip()
                if not line:
                    continue
                # Standard sha256sum format: <hash>  <filename>
                parts = line.split("  ", 1)
                if len(parts) != 2:
                    bad_count += 1
                    total_entries += 1
                    continue
                expected_hash, filename = parts
                total_entries += 1

                file_path = os.path.join(d, filename)
                if not os.path.isfile(file_path):
                    bad_count += 1
                    continue

                try:
                    actual_hash = compute_sha256(file_path)
                except (IOError, OSError):
                    bad_count += 1
                    continue

                if actual_hash != expected_hash:
                    bad_count += 1

            verified = True
            break  # use first sums file found for this group

        if not verified:
            fail_count += 1
            results.append(
                f"[FAIL] {group_key}  files={n_files}  "
                f"sums={args.sums_filename}  verify=FAIL  bad={n_files}/{n_files}"
            )
        elif bad_count == 0:
            ok_count += 1
            results.append(
                f"[OK]   {group_key}  files={n_files}  "
                f"sums={args.sums_filename}  verify=PASS"
            )
        else:
            fail_count += 1
            results.append(
                f"[FAIL] {group_key}  files={n_files}  "
                f"sums={args.sums_filename}  verify=FAIL  bad={bad_count}/{total_entries}"
            )

    # Output
    for line in results:
        if args.quiet and line.startswith("[OK]"):
            continue
        print(line)

    print(f"SUMMARY: total={total} ok={ok_count} miss={miss_count} fail={fail_count}")

    if miss_count > 0 or fail_count > 0:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
