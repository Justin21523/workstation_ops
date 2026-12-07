#!/usr/bin/env python3
"""rehearsal-audit3: Read-only audit of flat backup groups with SHA256SUMS verification."""

import argparse
import hashlib
import json
import os
import re
import sys

DEFAULT_DIRS = ["/home/justin/Downloads", "/mnt/backup6tb/downloads_mirror"]
DEFAULT_PATTERN = r"(?P<prefix>.+?)_(?P<date>\d{8})_(?P<time>\d{6})_(?P<name>.+)"
DEFAULT_SUMS_FILENAME = "SHA256SUMS"


def sha256_file(filepath):
    """Compute SHA-256 hex digest of a file. Returns None on read error."""
    h = hashlib.sha256()
    try:
        with open(filepath, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                h.update(chunk)
    except (OSError, IOError):
        return None
    return h.hexdigest()


def parse_sums_file(filepath):
    """Parse a SHA256SUMS file. Returns list of (hash, filename) or None on error."""
    entries = []
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n\r")
                if not line:
                    continue
                # Standard format: <64-hex>  <filename>  (two spaces)
                # Binary mode:     <64-hex> *<filename>
                if len(line) >= 66 and line[64] == " " and line[65] in (" ", "*"):
                    h = line[:64]
                    fname = line[66:]
                else:
                    parts = line.split("  ", 1)
                    if len(parts) == 2 and len(parts[0]) == 64:
                        h = parts[0]
                        fname = parts[1]
                    else:
                        continue
                entries.append((h, fname))
    except (OSError, IOError):
        return None
    return entries


def main():
    parser = argparse.ArgumentParser(
        prog="rehearsal-audit3",
        description="Read-only audit of flat backup groups with SHA256SUMS verification.",
    )
    parser.add_argument(
        "--dir",
        action="append",
        default=None,
        help="Directory to scan (repeatable). Default: /home/justin/Downloads, /mnt/backup6tb/downloads_mirror",
    )
    parser.add_argument(
        "--pattern",
        default=DEFAULT_PATTERN,
        help='Regex pattern for flat backup filenames (named group "prefix" for grouping)',
    )
    parser.add_argument(
        "--sums-filename",
        default=DEFAULT_SUMS_FILENAME,
        help="Checksum filename within each group (default: SHA256SUMS)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Only output anomalous groups (missing SHA256SUMS or checksum failure)",
    )

    args = parser.parse_args()

    dirs = args.dir if args.dir else DEFAULT_DIRS

    # Validate directories
    for d in dirs:
        if not os.path.isdir(d):
            print(f"錯誤: 目錄不存在或不可讀: {d}", file=sys.stderr)
            sys.exit(2)
        if not os.access(d, os.R_OK):
            print(f"錯誤: 目錄不可讀: {d}", file=sys.stderr)
            sys.exit(2)

    # Compile pattern
    try:
        pattern = re.compile(args.pattern)
    except re.error as e:
        print(f"錯誤: 無效的正則表達式: {e}", file=sys.stderr)
        sys.exit(2)

    # Scan directories and collect groups
    # key: (group_key, dir_path) -> list of filenames
    groups = {}

    for d in dirs:
        try:
            entries = os.listdir(d)
        except OSError as e:
            print(f"錯誤: 無法讀取目錄 {d}: {e}", file=sys.stderr)
            sys.exit(2)

        for fname in entries:
            m = pattern.match(fname)
            if not m:
                continue
            prefix = m.group("prefix")
            date = m.group("date")
            time = m.group("time")
            group_key = f"{prefix}_{date}_{time}_"
            full_path = os.path.join(d, fname)
            if not os.path.isfile(full_path):
                continue
            key = (group_key, d)
            if key not in groups:
                groups[key] = []
            groups[key].append(fname)

    # Process each group
    results = []
    for (group_key, dir_path), files in sorted(groups.items()):
        file_count = len(files)
        sums_filename = group_key + args.sums_filename

        has_sums = sums_filename in files

        if not has_sums:
            results.append({
                "prefix": group_key,
                "dir": dir_path,
                "file_count": file_count,
                "has_sums": False,
                "checksum_ok": None,
                "failed_files": [],
                "status": "MISSING",
            })
            continue

        # Verify checksums
        sums_path = os.path.join(dir_path, sums_filename)
        entries = parse_sums_file(sums_path)

        if entries is None:
            results.append({
                "prefix": group_key,
                "dir": dir_path,
                "file_count": file_count,
                "has_sums": True,
                "checksum_ok": False,
                "failed_files": ["(無法讀取 SHA256SUMS)"],
                "status": "FAIL",
            })
            continue

        failed_files = []
        for expected_hash, ref_filename in entries:
            ref_path = os.path.join(dir_path, ref_filename)
            actual_hash = sha256_file(ref_path)
            if actual_hash is None or actual_hash != expected_hash:
                failed_files.append(ref_filename)

        if failed_files:
            results.append({
                "prefix": group_key,
                "dir": dir_path,
                "file_count": file_count,
                "has_sums": True,
                "checksum_ok": False,
                "failed_files": failed_files,
                "status": "FAIL",
            })
        else:
            results.append({
                "prefix": group_key,
                "dir": dir_path,
                "file_count": file_count,
                "has_sums": True,
                "checksum_ok": True,
                "failed_files": [],
                "status": "OK",
            })

    # Categorise
    missing = [r for r in results if r["status"] == "MISSING"]
    failed = [r for r in results if r["status"] == "FAIL"]
    ok = [r for r in results if r["status"] == "OK"]

    # Output
    if args.json:
        output = {
            "scanned_dirs": dirs,
            "pattern": args.pattern,
            "groups": [
                {
                    "prefix": r["prefix"],
                    "dir": r["dir"],
                    "file_count": r["file_count"],
                    "has_sums": r["has_sums"],
                    "checksum_ok": r["checksum_ok"],
                    "failed_files": r["failed_files"],
                }
                for r in results
            ],
            "summary": {
                "total": len(results),
                "missing_sums": len(missing),
                "checksum_fail": len(failed),
                "passed": len(ok),
            },
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))
    else:
        print("=== rehearsal-audit3 報告 ===")
        print(f"掃描目錄: {', '.join(dirs)}")
        print("命名規則: <prefix>_YYYYMMDD_HHMMSS_<name>")
        print(f"校驗檔名: {args.sums_filename}")
        print()

        if not args.quiet:
            print("--- 缺少 SHA256SUMS 的組 ---")
            if missing:
                for r in missing:
                    print(
                        f"[MISSING] {r['prefix']}  目錄={r['dir']}  檔數={r['file_count']}"
                    )
            else:
                print("(無)")
            print()

            print("--- 校驗失敗的組 ---")
            if failed:
                for r in failed:
                    print(
                        f"[FAIL] {r['prefix']}  目錄={r['dir']}  檔數={r['file_count']}  失敗檔案={', '.join(r['failed_files'])}"
                    )
            else:
                print("(無)")
            print()

            print("--- 通過校驗的組 ---")
            if ok:
                for r in ok:
                    print(
                        f"[OK] {r['prefix']}  目錄={r['dir']}  檔數={r['file_count']}"
                    )
            else:
                print("(無)")
            print()
        else:
            if missing:
                print("--- 缺少 SHA256SUMS 的組 ---")
                for r in missing:
                    print(
                        f"[MISSING] {r['prefix']}  目錄={r['dir']}  檔數={r['file_count']}"
                    )
                print()
            if failed:
                print("--- 校驗失敗的組 ---")
                for r in failed:
                    print(
                        f"[FAIL] {r['prefix']}  目錄={r['dir']}  檔數={r['file_count']}  失敗檔案={', '.join(r['failed_files'])}"
                    )
                print()

        print(
            f"摘要: 共 {len(results)} 組 | 缺少SHA256SUMS={len(missing)} | 校驗失敗={len(failed)} | 通過={len(ok)}"
        )

    # Exit code
    if missing or failed:
        sys.exit(1)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()
