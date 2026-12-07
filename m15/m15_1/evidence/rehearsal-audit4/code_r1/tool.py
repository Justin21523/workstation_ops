#!/usr/bin/env python3
"""rehearsal-audit4: 唯讀掃描平鋪備份組，檢查 SHA256SUMS 並校驗。"""

import argparse
import hashlib
import os
import re
import sys


def sha256_file(path, chunk_size=65536):
    """計算檔案的 SHA256，分塊讀取以節省記憶體。"""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def parse_sha256sums(text):
    """解析 SHA256SUMS 內容，回傳 [(hash, filename), ...]。"""
    entries = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # 格式: <hash>  <filename> 或 <hash> *<filename>
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        expected_hash = parts[0]
        filename = parts[1].lstrip('*')
        entries.append((expected_hash, filename))
    return entries


def main():
    parser = argparse.ArgumentParser(
        description='Rehearsal audit: 掃描平鋪備份組並校驗 SHA256SUMS')
    parser.add_argument(
        '--path', action='append', default=None,
        help='要掃描的目錄路徑（可重複）')
    parser.add_argument(
        '--pattern',
        default=r'^(.+?)_(\d{8})_(\d{6})_(.+)$',
        help='平鋪備份命名 regex')
    parser.add_argument(
        '--quiet', action='store_true',
        help='僅輸出有問題的組')
    args = parser.parse_args()

    paths = args.path if args.path else [
        '/home/justin/Downloads',
        '/mnt/backup6tb/downloads_mirror',
    ]

    # 編譯 regex
    try:
        pattern = re.compile(args.pattern)
    except re.error as e:
        print(f"錯誤: 無效的 regex: {e}", file=sys.stderr)
        sys.exit(2)

    # 檢查所有路徑是否存在且可讀
    for p in paths:
        if not os.path.exists(p):
            print(f"錯誤: 路徑不存在: {p}", file=sys.stderr)
            sys.exit(2)
        if not os.path.isdir(p):
            print(f"錯誤: 路徑不是目錄: {p}", file=sys.stderr)
            sys.exit(2)
        if not os.access(p, os.R_OK):
            print(f"錯誤: 無權限讀取: {p}", file=sys.stderr)
            sys.exit(2)

    # 掃描並分組
    results = []  # (dirpath, prefix, status, detail)

    for dirpath in paths:
        try:
            entries = os.listdir(dirpath)
        except PermissionError:
            print(f"錯誤: 無權限讀取: {dirpath}", file=sys.stderr)
            sys.exit(2)
        except OSError as e:
            print(f"錯誤: 無法讀取目錄 {dirpath}: {e}", file=sys.stderr)
            sys.exit(2)

        # 依前綴分組
        groups = {}  # prefix -> set of filenames
        for fname in entries:
            m = pattern.match(fname)
            if m:
                prefix = f"{m.group(1)}_{m.group(2)}_{m.group(3)}_"
                groups.setdefault(prefix, set()).add(fname)

        # 處理每個組
        for prefix in sorted(groups.keys()):
            filenames = groups[prefix]
            sha256sums_name = f"{prefix}SHA256SUMS"

            if sha256sums_name not in filenames:
                results.append((dirpath, prefix, 'MISSING', None))
                continue

            # 讀取 SHA256SUMS
            sha_path = os.path.join(dirpath, sha256sums_name)
            try:
                with open(sha_path, 'r', encoding='utf-8') as f:
                    sha_text = f.read()
            except (IOError, OSError) as e:
                results.append((dirpath, prefix, 'FAIL',
                                f"無法讀取 SHA256SUMS: {e}"))
                continue

            # 解析並校驗
            entries_list = parse_sha256sums(sha_text)
            fail_found = False
            fail_detail = None
            verified_count = 0

            for expected_hash, filename in entries_list:
                # 跳過 SHA256SUMS 自身
                if filename == sha256sums_name:
                    continue

                file_path = os.path.join(dirpath, filename)
                try:
                    actual_hash = sha256_file(file_path)
                except (IOError, OSError):
                    if not fail_found:
                        fail_found = True
                        fail_detail = (f"{filename} "
                                       f"(期望 {expected_hash} 實際 無法讀取)")
                    continue

                verified_count += 1
                if actual_hash != expected_hash:
                    if not fail_found:
                        fail_found = True
                        fail_detail = (f"{filename} "
                                       f"(期望 {expected_hash} 實際 {actual_hash})")

            if fail_found:
                results.append((dirpath, prefix, 'FAIL', fail_detail))
            else:
                results.append((dirpath, prefix, 'OK', verified_count))

    # 依路徑→前綴排序
    results.sort(key=lambda x: (x[0], x[1]))

    # 輸出
    total = len(results)
    ok_count = 0
    missing_count = 0
    fail_count = 0

    for dirpath, prefix, status, detail in results:
        if status == 'MISSING':
            missing_count += 1
            print(f"[MISSING] {dirpath}  {prefix}  SHA256SUMS 不存在")
        elif status == 'FAIL':
            fail_count += 1
            print(f"[FAIL]    {dirpath}  {prefix}  校驗失敗: {detail}")
        elif status == 'OK':
            ok_count += 1
            if not args.quiet:
                print(f"[OK]      {dirpath}  {prefix}  {detail} 檔校驗通過")

    print(f"SUMMARY: {total} 組，{ok_count} 通過，"
          f"{missing_count} 缺SHA256SUMS，{fail_count} 校驗失敗")

    if missing_count > 0 or fail_count > 0:
        sys.exit(1)
    sys.exit(0)


if __name__ == '__main__':
    main()
