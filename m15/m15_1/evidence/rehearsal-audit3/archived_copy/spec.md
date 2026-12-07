# rehearsal-audit3 規格

## 用途

唯讀掃描指定目錄中符合 `<前綴>_YYYYMMDD_HHMMSS_<名稱>` 命名規則的平鋪備份檔案，按前綴分組後檢查每組是否含有 `SHA256SUMS` 檔案並逐一校驗，最終列出「缺少 SHA256SUMS」或「校驗失敗」的組別。不修改、不建立、不刪除任何檔案。

## 輸入

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--dir DIR` | 要掃描的目錄，可重複使用以指定多個目錄 | `/home/justin/Downloads` 與 `/mnt/backup6tb/downloads_mirror` |
| `--pattern PATTERN` | 平鋪備份檔名正則（命名群組 `prefix` 為分組依據） | `(?P<prefix>.+?)_(?P<date>\d{8})_(?P<time>\d{6})_(?P<name>.+)` |
| `--sums-filename NAME` | 每組內校驗檔的檔名 | `SHA256SUMS` |
| `--json` | 以 JSON 格式輸出結果（預設為人類可讀表格） | 關閉 |
| `--quiet` | 僅輸出異常組（缺少 SHA256SUMS 或校驗失敗），省略正常組 | 關閉 |
| `--help` | 顯示用法 | — |

所有路徑皆須能透過 `--dir` 覆寫；工具不得硬編碼任何絕對路徑。

## 輸出

### 人類可讀模式（預設）

```
=== rehearsal-audit3 報告 ===
掃描目錄: /home/justin/Downloads, /mnt/backup6tb/downloads_mirror
命名規則: <prefix>_YYYYMMDD_HHMMSS_<name>
校驗檔名: SHA256SUMS

--- 缺少 SHA256SUMS 的組 ---
[MISSING] m14_1_20261207_011351_  目錄=/home/justin/Downloads  檔數=2
[MISSING] m14_5_20261207_192437_  目錄=/home/justin/Downloads  檔數=40
[MISSING] m40b2_20261122_103808_  目錄=/home/justin/Downloads  檔數=2
[MISSING] m14_1_20261207_011351_  目錄=/mnt/backup6tb/downloads_mirror  檔數=2
[MISSING] m14_4_20261207_174349_  目錄=/mnt/backup6tb/downloads_mirror  檔數=29
[MISSING] m14_5_20261207_192437_  目錄=/mnt/backup6tb/downloads_mirror  檔數=40
[MISSING] m40b2_20261122_103808_  目錄=/mnt/backup6tb/downloads_mirror  檔數=2

--- 校驗失敗的組 ---
(無)

--- 通過校驗的組 ---
[OK] m14_2_final_20261207_131423_  目錄=/home/justin/Downloads  檔數=112
...（略）

摘要: 共 24 組 | 缺少SHA256SUMS=7 | 校驗失敗=0 | 通過=17
```

### JSON 模式（`--json`）

輸出單一 JSON 物件，欄位：`scanned_dirs`、`pattern`、`groups[]`（每組含 `prefix`、`dir`、`file_count`、`has_sums`、`checksum_ok`、`failed_files[]`）、`summary`。

### 結束碼規則

| 結束碼 | 條件 |
|--------|------|
| `0` | 所有組皆有 SHA256SUMS 且校驗全過 |
| `1` | 至少一組缺少 SHA256SUMS 或校驗失敗 |
| `2` | 參數錯誤、目錄不存在或不可讀 |

## 真實樣本與預期結果

### 樣本 1：掃描兩個真實目錄，預期列出缺少 SHA256SUMS 的組

根據真實環境事實：

- `/home/justin/Downloads` 中缺少 SHA256SUMS 的組：`m14_1_20261207_011351_`（2 檔）、`m14_5_20261207_192437_`（40 檔）、`m40b2_20261122_103808_`（2 檔）。
- `/mnt/backup6tb/downloads_mirror` 中缺少 SHA256SUMS 的組：`m14_1_20261207_011351_`（2 檔）、`m14_4_20261207_174349_`（29 檔）、`m14_5_20261207_192437_`（40 檔）、`m40b2_20261122_103808_`（2 檔）。

預期輸出包含上述 7 筆 `[MISSING]` 行，結束碼為 `1`。

### 樣本 2：僅掃描 mirror 目錄，預期出現 m14_4_20261207_174349_ 為 MISSING

```
[MISSING] m14_4_20261207_174349_  目錄=/mnt/backup6tb/downloads_mirror  檔數=29
```

此組在 `/home/justin/Downloads` 不存在（Downloads 中對應的是 `m14_4_20261207_175007_`），故僅在 mirror 目錄被標記。

```json tf_meta
{
  "entry": "tool.py",
  "resource": "CPU",
  "read_paths": ["/home/justin/Downloads", "/mnt/backup6tb/downloads_mirror"],
  "write_paths": [],
  "network": false,
  "samples": [
    {
      "args": ["--dir", "/home/justin/Downloads", "--dir", "/mnt/backup6tb/downloads_mirror"],
      "expect_rc": 1,
      "expect_contains": [
        "[MISSING] m14_1_20261207_011351_",
        "[MISSING] m14_5_20261207_192437_",
        "[MISSING] m40b2_20261122_103808_",
        "[MISSING] m14_4_20261207_174349_",
        "缺少SHA256SUMS=7"
      ],
      "expect_not_contains": [
        "[FAIL]",
        "Permission denied"
      ]
    },
    {
      "args": ["--dir", "/mnt/backup6tb/downloads_mirror", "--quiet"],
      "expect_rc": 1,
      "expect_contains": [
        "[MISSING] m14_4_20261207_174349_  目錄=/mnt/backup6tb/downloads_mirror  檔數=29",
        "[MISSING] m14_1_20261207_011351_  目錄=/mnt/backup6tb/downloads_mirror  檔數=2",
        "[MISSING] m14_5_20261207_192437_  目錄=/mnt/backup6tb/downloads_mirror  檔數=40",
        "[MISSING] m40b2_20261122_103808_  目錄=/mnt/backup6tb/downloads_mirror  檔數=2"
      ],
      "expect_not_contains": [
        "[OK] m14_2_final_20261207_131423_",
        "[OK] m14_3_20261207_135229_"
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
