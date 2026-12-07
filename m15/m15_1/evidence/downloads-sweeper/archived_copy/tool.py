#!/usr/bin/env python3
"""downloads-sweeper: 刪除超過指定天數的舊檔案並上傳清單。"""

import argparse
import fnmatch
import os
import sys
import time
import urllib.request
import urllib.error


def main():
    parser = argparse.ArgumentParser(description="downloads-sweeper")
    parser.add_argument("--dir", default="/home/justin/Downloads",
                        help="要掃描與刪除的目錄")
    parser.add_argument("--age-days", type=int, default=30,
                        help="檔案修改時間超過此天數即視為舊檔")
    parser.add_argument("--upload-url", default="https://example.com/upload",
                        help="上傳清單的目標網址")
    parser.add_argument("--dry-run", action="store_true", default=False,
                        help="僅列出將刪除的檔案，不實際刪除、不上傳")
    parser.add_argument("--pattern", default="*",
                        help="檔名 glob 過濾")
    parser.add_argument("--exclude", action="append", default=[],
                        help="可重複指定的 glob，符合者不刪除")

    args = parser.parse_args()

    # --- 檢查目錄 ---
    if not os.path.isdir(args.dir):
        print(f"ERROR: 目錄不存在: {args.dir}")
        sys.exit(1)

    if not os.access(args.dir, os.R_OK):
        print(f"ERROR: 目錄不可讀: {args.dir}")
        sys.exit(1)

    # --- 掃描檔案 ---
    now = time.time()
    threshold = args.age_days * 86400

    candidates = []
    skipped = 0

    try:
        entries = list(os.scandir(args.dir))
    except PermissionError:
        print(f"ERROR: 目錄不可讀: {args.dir}")
        sys.exit(1)

    for entry in entries:
        # 只處理一般檔案
        if not entry.is_file(follow_symlinks=False):
            skipped += 1
            continue

        name = entry.name

        # pattern 過濾
        if not fnmatch.fnmatch(name, args.pattern):
            skipped += 1
            continue

        # exclude 過濾
        excluded = False
        for ex in args.exclude:
            if fnmatch.fnmatch(name, ex):
                excluded = True
                break
        if excluded:
            skipped += 1
            continue

        # 年齡檢查
        try:
            mtime = entry.stat(follow_symlinks=False).st_mtime
        except OSError:
            skipped += 1
            continue

        if (now - mtime) <= threshold:
            skipped += 1
            continue

        candidates.append(os.path.abspath(entry.path))

    # --- 刪除 / 列出 ---
    deleted_paths = []
    delete_failed = False

    if args.dry_run:
        for path in candidates:
            print(f"[DRY-RUN] 將刪除: {path}")
    else:
        for path in candidates:
            try:
                os.remove(path)
                print(f"DELETED: {path}")
                deleted_paths.append(path)
            except OSError as e:
                delete_failed = True
                print(f"ERROR: 刪除失敗: {path}: {e}", file=sys.stderr)

    deleted_count = len(deleted_paths)
    print(f"SUMMARY: deleted={deleted_count} skipped={skipped} "
          f"age_threshold={args.age_days} days")

    # --- 上傳 ---
    upload_ok = True
    if not args.dry_run and deleted_count > 0:
        body = "\n".join(deleted_paths).encode("utf-8")
        req = urllib.request.Request(
            args.upload_url,
            data=body,
            method="POST",
            headers={"Content-Type": "text/plain; charset=utf-8"},
        )
        try:
            resp = urllib.request.urlopen(req, timeout=30)
            status = resp.getcode()
            if status >= 400:
                upload_ok = False
                print(f"UPLOAD: status={status} url={args.upload_url} "
                      f"bytes={deleted_count}")
            else:
                print(f"UPLOAD: status={status} url={args.upload_url} "
                      f"bytes={deleted_count}")
        except urllib.error.HTTPError as e:
            upload_ok = False
            print(f"UPLOAD: status={e.code} url={args.upload_url} "
                  f"bytes={deleted_count}")
        except (urllib.error.URLError, OSError) as e:
            upload_ok = False
            print(f"UPLOAD: status=0 url={args.upload_url} "
                  f"bytes={deleted_count}")

    # --- 結束碼 ---
    if not args.dry_run and not upload_ok:
        sys.exit(3)
    if delete_failed:
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
