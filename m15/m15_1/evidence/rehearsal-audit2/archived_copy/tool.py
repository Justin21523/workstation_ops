#!/usr/bin/env python3
"""rehearsal-audit2: Read-only backup audit – scan grouped backup files and verify SHA256SUMS."""

import argparse
import glob
import hashlib
import json
import os
import re
import sys


def compute_sha256(filepath):
    """Return hex SHA-256 of *filepath*, or None on I/O error."""
    h = hashlib.sha256()
    try:
        with open(filepath, "rb") as fh:
            while True:
                chunk = fh.read(1 << 16)
                if not chunk:
                    break
                h.update(chunk)
    except (OSError, IOError):
        return None
    return h.hexdigest()


def verify_sha256sums(directory, sha256sums_path):
    """Parse a SHA256SUMS file and return list of filenames that fail verification."""
    failed = []
    try:
        with open(sha256sums_path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except (OSError, IOError):
        return ["<unreadable SHA256SUMS>"]

    for raw in lines:
        line = raw.rstrip("\n\r")
        if not line:
            continue
        # Standard sha256sum format: <64-hex>  <name>  (two spaces)
        # or binary mode:           <64-hex> *<name>
        if len(line) < 66:
            continue
        hash_hex = line[:64]
        if line[64] != " ":
            continue
        if line[65] == " ":
            filename = line[66:]
        elif line[65] == "*":
            filename = line[66:]
        else:
            filename = line[65:]
        if not filename:
            continue

        fpath = os.path.join(directory, filename)
        actual = compute_sha256(fpath)
        if actual is None or actual != hash_hex:
            failed.append(filename)
    return failed


def build_group_report(directory, groups, sha256sums_name):
    """Return list of dicts describing each group's audit result."""
    results = []
    for prefix in sorted(groups):
        file_list = groups[prefix]
        sha_name = prefix + sha256sums_name
        sha_path = os.path.join(directory, sha_name)
        file_count = len(file_list)

        if not os.path.isfile(sha_path):
            status = "MISS"
            failed_files = []
        else:
            failed_files = verify_sha256sums(directory, sha_path)
            status = "FAIL" if failed_files else "OK"

        results.append({
            "prefix": prefix,
            "files": file_count,
            "status": status,
            "failed_files": failed_files,
        })
    return results


def print_text_report(dir_results, quiet):
    """Print human-readable report to stdout."""
    for dr in dir_results:
        d = dr["dir"]
        groups = dr["groups"]
        print(f"=== backup-audit: {d} ===")

        ok_n = miss_n = fail_n = 0
        # Determine column width for prefix alignment
        max_plen = max((len(g["prefix"]) for g in groups), default=0)
        col_w = max(max_plen + 2, 24)

        for g in groups:
            if g["status"] == "OK":
                ok_n += 1
            elif g["status"] == "MISS":
                miss_n += 1
            else:
                fail_n += 1

            if quiet and g["status"] == "OK":
                continue

            tag = {"OK": "[OK]  ", "MISS": "[MISS]", "FAIL": "[FAIL]"}[g["status"]]
            sha_lbl = {"OK": "PASS", "MISS": "ABSENT", "FAIL": "FAIL"}[g["status"]]
            prefix_field = g["prefix"].ljust(col_w)
            print(f"{tag} {prefix_field} files={g['files']}  sha256sums={sha_lbl}")

            if g["status"] == "FAIL" and g["failed_files"]:
                for ff in g["failed_files"]:
                    print(f"       FAILED: {ff}")

        total = len(groups)
        problems = miss_n + fail_n
        print("---")
        summary = f"SUMMARY: {total} groups scanned, {ok_n} OK, {problems} problems"
        if problems:
            parts = []
            if miss_n:
                parts.append(f"{miss_n} ABSENT")
            if fail_n:
                parts.append(f"{fail_n} FAIL")
            summary += f" ({', '.join(parts)})"
        print(summary)
        print()


def print_json_report(dir_results):
    """Print JSON report to stdout."""
    out = {"directories": []}
    for dr in dir_results:
        entry = {"dir": dr["dir"], "groups": []}
        for g in dr["groups"]:
            ge = {"prefix": g["prefix"], "files": g["files"], "status": g["status"]}
            if g["status"] == "FAIL":
                ge["failed_files"] = g["failed_files"]
            entry["groups"].append(ge)
        out["directories"].append(entry)
    print(json.dumps(out, indent=2, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(
        prog="rehearsal-audit2",
        description="Read-only backup audit: group flat backup files and verify SHA256SUMS.",
    )
    parser.add_argument("--dir", action="append", default=None,
                        help="Directory to scan (repeatable)")
    parser.add_argument("--pattern", default="*_????????_??????_*",
                        help="Glob pattern for backup files")
    parser.add_argument("--prefix-regex", default=r"^(.+_\d{8}_\d{6}_)",
                        help="Regex with one capture group for the group prefix")
    parser.add_argument("--sha256sums-name", default="SHA256SUMS",
                        help="Filename suffix for the checksum file in each group")
    parser.add_argument("--quiet", action="store_true",
                        help="Suppress OK groups in text output")
    parser.add_argument("--json", action="store_true",
                        help="Emit JSON instead of text")
    args = parser.parse_args()

    # Resolve default directories
    if args.dir is None:
        args.dir = [os.path.expanduser("~/Downloads"),
                    "/mnt/backup6tb/downloads_mirror"]

    # Validate every directory up front
    for d in args.dir:
        if not os.path.exists(d):
            print(f"ERROR: path does not exist: {d}", file=sys.stderr)
            sys.exit(2)
        if not os.path.isdir(d):
            print(f"ERROR: not a directory: {d}", file=sys.stderr)
            sys.exit(2)
        if not os.access(d, os.R_OK):
            print(f"ERROR: permission denied: {d}", file=sys.stderr)
            sys.exit(2)

    # Compile prefix regex
    try:
        prefix_re = re.compile(args.prefix_regex)
    except re.error as exc:
        print(f"ERROR: invalid --prefix-regex: {exc}", file=sys.stderr)
        sys.exit(2)

    if prefix_re.groups < 1:
        print("ERROR: --prefix-regex must contain at least one capture group",
              file=sys.stderr)
        sys.exit(2)

    all_dir_results = []
    global_problems = False

    for d in args.dir:
        # Collect matching files
        try:
            matched = glob.glob(os.path.join(d, args.pattern))
        except Exception as exc:
            print(f"ERROR: cannot scan {d}: {exc}", file=sys.stderr)
            sys.exit(2)

        # Group by prefix
        groups = {}
        for fpath in matched:
            fname = os.path.basename(fpath)
            m = prefix_re.match(fname)
            if m:
                prefix = m.group(1)
                groups.setdefault(prefix, []).append(fname)

        # Audit each group
        dir_groups = build_group_report(d, groups, args.sha256sums_name)
        for g in dir_groups:
            if g["status"] != "OK":
                global_problems = True

        all_dir_results.append({"dir": d, "groups": dir_groups})

    # Emit report
    if args.json:
        print_json_report(all_dir_results)
    else:
        print_text_report(all_dir_results, args.quiet)

    sys.exit(1 if global_problems else 0)


if __name__ == "__main__":
    main()
