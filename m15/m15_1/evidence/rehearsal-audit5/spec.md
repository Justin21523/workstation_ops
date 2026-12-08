# rehearsal-audit5 規格

## 用途

唯讀備份稽核工具：掃描指定目錄中符合 `<前綴>_YYYYMMDD_HHMMSS_<名稱>` 平鋪備份命名的檔案，按前綴分組，檢查每組是否含有對應的 SHA256SUMS 檔案並校驗全部雜湊值，列出缺少 SHA256SUMS 或校驗失敗的組。不修改任何檔案。

## 輸入

| 參數 | 說明 | 預設值 |
| :---- | :---- | :---- |
| `--dir DIR` | 要稽核的目錄（可重複指定） | `/home/justin/Downloads` 與 `/mnt/backup6tb/downloads_mirror` |
| `--pattern PATTERN` | 平鋪備份命名 glob/regex | `<prefix>_YYYYMMDD_HHMMSS_<name>` |
| `--json` | 以 JSON 格式輸出結果 | 關閉（預設為人類可讀文字） |
| `--quiet` | 僅輸出有問題的組 | 關閉 |

所有路徑均可由 `--dir` 覆寫；不硬編碼任何路徑。

## 輸出

**stdout（預設文字模式）：**

```
=== rehearsal-audit5 ===
Scanned: /home/justin/Downloads
Scanned: /mnt/backup6tb/downloads_mirror

--- PROBLEMS ---
[MISSING_SHA256SUMS] m14_1_20261207_011351_  (dir: /home/justin/Downloads, files: 2)
[MISSING_SHA256SUMS] m14_5_20261207_192437_  (dir: /home/justin/Downloads, files: 40)
[MISSING_SHA256SUMS] m40b2_20261122_103808_  (dir: /home/justin/Downloads, files: 2)
[MISSING_SHA256SUMS] m14_1_20261207_011351_  (dir: /mnt/backup6tb/downloads_mirror, files: 2)
[MISSING_SHA256SUMS] m14_4_20261207_174349_  (dir: /mnt/backup6tb/downloads_mirror, files: 29)
[MISSING_SHA256SUMS] m14_5_20261207_192437_  (dir: /mnt/backup6tb/downloads_mirror, files: 40)
[MISSING_SHA256SUMS] m40b2_20261122_103808_  (dir: /mnt/backup6tb/downloads_mirror, files: 2)
[CHECKSUM_FAIL] <prefix>  (dir: …, failed: <file1>, <file2>, …)

--- SUMMARY ---
Total groups scanned: N
Groups OK: N
Groups MISSING_SHA256SUMS: N
Groups CHECKSUM_FAIL: N
```

**結束碼規則：**

| 結束碼 | 條件 |
| :---- | :---- |
| 0 | 所有組皆有 SHA256SUMS 且校驗全過 |
| 1 | 至少一組缺少 SHA256SUMS 或校驗失敗 |
| 2 | 無法存取指定目錄（權限、不存在等） |

## 真實樣本與預期結果

### 樣本 1：稽核 \~/Downloads（/home/justin/Downloads）

該目錄有 11 組前綴符合平鋪備份命名。其中 3 組缺少 SHA256SUMS：

- `m14_1_20261207_011351_`（2 檔，無 SHA256SUMS）  
- `m14_5_20261207_192437_`（40 檔，無 SHA256SUMS）  
- `m40b2_20261122_103808_`（2 檔，無 SHA256SUMS）

其餘 8 組（如 `m14_2_final_20261207_131423_`、`m14_3_20261207_135229_`、`m14_4_20261207_175007_`、`m14_5_20261207_185530_`、`m14_5_20261207_192448_`、`m14_closure_20261207_192437_` 等）皆有對應 SHA256SUMS 檔案，校驗通過後不應出現在 PROBLEMS 區塊。

### 樣本 2：稽核 /mnt/backup6tb/downloads\_mirror

該目錄有 13 組前綴。其中 4 組缺少 SHA256SUMS：

- `m14_1_20261207_011351_`（2 檔）  
- `m14_4_20261207_174349_`（29 檔）  
- `m14_5_20261207_192437_`（40 檔）  
- `m40b2_20261122_103808_`（2 檔）

其餘 9 組皆有 SHA256SUMS 檔案，校驗通過後不應出現在 PROBLEMS 區塊。

```
{
  "entry": "tool.py",
  "resource": "CPU",
  "read_paths": ["/home/justin/Downloads", "/mnt/backup6tb/downloads_mirror"],
  "write_paths": [],
  "network": false,
  "samples": [
    {
      "args": ["--dir", "/home/justin/Downloads"],
      "expect_rc": 1,
      "expect_contains": [
        "MISSING_SHA256SUMS",
        "m14_1_20261207_011351_",
        "m14_5_20261207_192437_",
        "m40b2_20261122_103808_",
        "/home/justin/Downloads"
      ],
      "expect_not_contains": [
        "m14_2_final_20261207_131423_",
        "m14_3_20261207_135229_",
        "m14_3b_20261207_140847_",
        "m14_3b_20261207_143111_",
        "m14_4_20261207_175007_",
        "m14_5_20261207_185530_",
        "m14_5_20261207_192448_",
        "m14_closure_20261207_192437_"
      ]
    },
    {
      "args": ["--dir", "/mnt/backup6tb/downloads_mirror"],
      "expect_rc": 1,
      "expect_contains": [
        "MISSING_SHA256SUMS",
        "m14_1_20261207_011351_",
        "m14_4_20261207_174349_",
        "m14_5_20261207_192437_",
        "m40b2_20261122_103808_",
        "/mnt/backup6tb/downloads_mirror"
      ],
      "expect_not_contains": [
        "m14_2_final_20261207_131423_",
        "m14_3_20261207_135229_",
        "m14_3b_20261207_140847_",
        "m14_3b_20261207_143111_",
        "m14_4_20261207_174358_",
        "m14_4_20261207_175007_",
        "m14_5_20261207_185530_",
        "m14_5_20261207_192448_",
        "m14_closure_20261207_192437_"
      ]
    }
  ]
}
```

## 資源等級

CPU

## 允許讀寫的路徑

讀：`/home/justin/Downloads`、`/mnt/backup6tb/downloads_mirror`（以及 `--dir` 指定的任何目錄） 寫：無

## 是否需要網路

否