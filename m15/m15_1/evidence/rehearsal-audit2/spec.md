# rehearsal-audit2 規格

## 用途

唯讀掃描指定目錄中符合 `<prefix>_YYYYMMDD_HHMMSS_<name>` 命名規則的平鋪備份檔案，按共同前綴（含時間戳）分組，檢查每組是否包含 `SHA256SUMS` 檔案並執行校驗，列出缺少 SHA256SUMS 或校驗失敗的組。不修改任何檔案。

## 輸入

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--dir DIR` | 要掃描的目錄（可重複使用以指定多個目錄） | `~/Downloads` 與 `/mnt/backup6tb/downloads_mirror/` |
| `--pattern GLOB` | 備份檔案命名 glob（用於辨識平鋪備份） | `*_????????_??????_*` |
| `--prefix-regex RE` | 從檔名提取分組前綴的正則（必須含一個捕獲群組代表 `<prefix>_YYYYMMDD_HHMMSS_` 部分） | `^(.+_\d{8}_\d{6}_)` |
| `--sha256sums-name NAME` | 每組中校驗檔的檔名後綴 | `SHA256SUMS` |
| `--quiet` | 只輸出有問題的組，省略全部通過的組 | 關閉（預設列出所有組） |
| `--json` | 以 JSON 格式輸出結果 | 關閉 |

所有路徑皆可用 `--dir` 覆寫；不硬編碼任何路徑。

## 輸出

### stdout（預設文字模式）

```
=== backup-audit: /home/justin/Downloads ===
[OK]   m14_2_final_20261207_131423_  files=112  sha256sums=PASS
[OK]   m14_3_20261207_135229_        files=61   sha256sums=PASS
[MISS] m14_1_20261207_011351_        files=2    sha256sums=ABSENT
[FAIL] m14_5_20261207_192437_        files=40   sha256sums=ABSENT
...
---
SUMMARY: 11 groups scanned, 8 OK, 3 problems (2 ABSENT, 1 FAIL)

=== backup-audit: /mnt/backup6tb/downloads_mirror ===
...
```

- `[OK]`：該組有 SHA256SUMS 且 `sha256sum -c` 全部通過。
- `[MISS]`：該組缺少 SHA256SUMS 檔案。
- `[FAIL]`：該組有 SHA256SUMS 但校驗失敗（列出失敗的檔案名）。

### 結束碼

| 結束碼 | 條件 |
|--------|------|
| 0 | 所有組均 OK（無 MISS、無 FAIL） |
| 1 | 至少一組為 MISS 或 FAIL |
| 2 | 執行錯誤（目錄不存在、權限不足等） |

## 真實樣本與預期結果

### 樣本 1：~/Downloads 中存在缺少 SHA256SUMS 的組

掃描 `/home/justin/Downloads`，其中 `m14_1_20261207_011351_`（2 檔）與 `m14_5_20261207_192437_`（40 檔）與 `m40b2_20261122_103808_`（2 檔）均無 SHA256SUMS 檔案。預期輸出包含 `[MISS]` 行與 `SUMMARY` 中計數 3 個問題組。

### 樣本 2：/mnt/backup6tb/downloads_mirror 中 m14_4 有兩組缺 SHA256SUMS

掃描 `/mnt/backup6tb/downloads_mirror`，其中 `m14_4_20261207_174349_`（29 檔）與 `m14_5_20261207_192437_`（40 檔）與 `m14_1_20261207_011351_`（2 檔）與 `m40b2_20261122_103808_`（2 檔）均無 SHA256SUMS。預期輸出包含 4 個 `[MISS]` 行。

### 樣本 3：全部通過的組（以 m14_2_final 為例）

`m14_2_final_20261207_131423_` 在兩個目錄中均存在（112 檔）且含 SHA256SUMS，假設校驗通過，預期輸出 `[OK]` 行，不含 `[MISS]` 或 `[FAIL]`。

```json tf_meta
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
        "[MISS] m14_1_20261207_011351_",
        "[MISS] m14_5_20261207_192437_",
        "[MISS] m40b2_20261122_103808_",
        "[OK]   m14_2_final_20261207_131423_",
        "SUMMARY: 11 groups scanned"
      ],
      "expect_not_contains": ["[FAIL]"]
    },
    {
      "args": ["--dir", "/mnt/backup6tb/downloads_mirror"],
      "expect_rc": 1,
      "expect_contains": [
        "[MISS] m14_1_20261207_011351_",
        "[MISS] m14_4_20261207_174349_",
        "[MISS] m14_5_20261207_192437_",
        "[MISS] m40b2_20261122_103808_",
        "[OK]   m14_2_final_20261207_131423_",
        "[OK]   m14_4_20261207_175007_",
        "SUMMARY: 13 groups scanned"
      ],
      "expect_not_contains": ["[FAIL]"]
    },
    {
      "args": ["--dir", "/home/justin/Downloads", "--quiet"],
      "expect_rc": 1,
      "expect_contains": [
        "[MISS] m14_1_20261207_011351_",
        "SUMMARY: 11 groups scanned, 8 OK, 3 problems"
      ],
      "expect_not_contains": [
        "[OK]   m14_2_final_20261207_131423_",
        "[OK]   m14_3_20261207_135229_"
      ]
    }
  ]
}
```

## 資源等級

CPU

## 允許讀寫的路徑

讀：`/home/justin/Downloads`、`/mnt/backup6tb/downloads_mirror`（以及 `--dir` 指定的任何目錄）
寫：無

## 是否需要網路

否
