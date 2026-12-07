#!/usr/bin/env python3
"""backup-audit: scan and compare flat backup directories."""

import argparse
import json
import os
import re
import sys


def scan_directory(path, pattern):
    """Scan a directory, return (all_files, conforming_groups, non_conforming_files)."""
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
        if in_src and in_mir:
            sc = len(src_groups[key])
            mc = len(mir_groups[key])
            if sc != mc:
                discrepancies.append((key, "count_mismatch", sc, mc))
        elif in_src:
            discrepancies.append((key, "source_only", len(src_groups[key]), 0))
        else:
            discrepancies.append((key, "mirror_only", 0, len(mir_groups[key])))

    # SHA256SUMS missing: groups present on BOTH sides but lacking SHA256SUMS
    sha_missing = []
    for key in all_keys:
        if key in src_groups and key in mir_groups:
            has_sha_src = any("SHA256SUMS" in f for f in src_groups[key])
            has_sha_mir = any("SHA256SUMS" in f for f in mir_groups[key])
            if not has_sha_src or not has_sha_mir:
                sha_missing.append(key)

    # --- Output ---
    if args.json:
        result = {
            "source": args.source,
            "mirror": args.mirror,
            "source_total_files": len(src_files),
            "source_conforming": sum(len(v) for v in src_groups.values()),
            "source_non_conforming": len(src_nonconf),
            "source_groups": len(src_groups),
            "mirror_total_files": len(mir_files),
            "mirror_conforming": sum(len(v) for v in mir_groups.values()),
            "mirror_non_conforming": len(mir_nonconf),
            "mirror_groups": len(mir_groups),
            "groups": {
                k: {
                    "source_count": len(src_groups.get(k, [])),
                    "mirror_count": len(mir_groups.get(k, [])),
                }
                for k in all_keys
            },
            "discrepancies": [
                {"group": d[0], "type": d[1], "source_count": d[2], "mirror_count": d[3]}
                for d in discrepancies
            ],
            "sha256sums_missing": sha_missing,
            "non_conforming_source": len(src_nonconf),
            "non_conforming_mirror": len(mir_nonconf),
        }
        print(json.dumps(result, indent=2))
    else:
        # SUMMARY (skipped with --quiet)
        if not args.quiet:
            print("=== SUMMARY ===")
            print(f"Source: {args.source}")
            print(f"  Total files: {len(src_files)}")
            print(f"  Conforming: {sum(len(v) for v in src_groups.values())}")
            print(f"  Non-conforming: {len(src_nonconf)}")
            print(f"  Groups: {len(src_groups)}")
            print(f"Mirror: {args.mirror}")
            print(f"  Total files: {len(mir_files)}")
            print(f"  Conforming: {sum(len(v) for v in mir_groups.values())}")
            print(f"  Non-conforming: {len(mir_nonconf)}")
            print(f"  Groups: {len(mir_groups)}")
            print("Groups:")
            for key in all_keys:
                sc = len(src_groups.get(key, []))
                mc = len(mir_groups.get(key, []))
                print(f"  {key} source={sc}, mirror={mc}")

        # DISCREPANCIES
        if discrepancies:
            print()
            print("=== DISCREPANCIES ===")
            for key, dtype, sc, mc in discrepancies:
                if dtype == "source_only":
                    print(f"  {key}: only in source ({sc} files)")
                elif dtype == "mirror_only":
                    print(f"  {key}: only in mirror ({mc} files)")
                else:
                    print(f"  {key}: count mismatch (source={sc}, mirror={mc})")

        # SHA256SUMS MISSING
        if sha_missing:
            print()
            print("=== SHA256SUMS MISSING ===")
            for key in sha_missing:
                print(f"  {key} MISSING")

        # NON-CONFORMING
        print()
        print("=== NON-CONFORMING ===")
        print(f"  Source: {len(src_nonconf)} files do not match naming pattern")
        print(f"  Mirror: {len(mir_nonconf)} files do not match naming pattern")

    sys.exit(0)


if __name__ == "__main__":
    main()
