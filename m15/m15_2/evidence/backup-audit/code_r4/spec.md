# backup-audit 規格

## 用途
掃描來源目錄與鏡像備份目錄中的平鋪備份檔案，依命名規則 `<前綴>_YYYYMMDD_HHMMSS_<名稱>` 分組，比對兩側差異、SHA256SUMS 完整性，支援 known_incomplete.json 已知清單豁免，並對每組標記狀態（OK / OK_MIRROR_ONLY / KNOWN / FAIL）與最終彙總。

## 輸入
| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--source PATH` | 來源目錄（待備份的原始位置） | `~/Downloads`（解析為 `/home/justin/Downloads`） |
| `--mirror PATH` | 鏡像備份目錄 | `/mnt/backup6tb/downloads_mirror` |
| `--pattern REGEX` | 備份命名規則（Python re） | `^(.+?)_(\d{8})_(\d{6})_(.+)$` |
| `--known PATH` | 已知不完整清單 JSON 路徑 | 與 tool.py 同目錄下的 `known_incomplete.json`（若不存在則視為空清單） |
| `--json` | 以 JSON 格式輸出結果 | 關閉（預設為人類可讀文字） |
| `--quiet` | 僅輸出 FAIL 與 KNOWN 組，省略 OK 組明細 | 關閉 |

所有路徑均可由參數覆寫，不硬編碼。

### known_incomplete.json 格式
```json
{
  "entries": [
    {"prefix": "m15_1_20261207_224028_ev_rehearsal-audit4_20261207_200955_", "reason": "中斷殘留", "date": "2026-12-07"},
    {"prefix": "agent_tool_backup-audit_20261207_222721_ev_20261207_222240_", "reason": "測試產物", "date": "2026-12-07"}
  ]
}
```
- `prefix`：與分組前綴完全匹配（含末尾底線）。
- 若某組前綴出現在清單中且該組原本會判為 FAIL，則改判為 **KNOWN**，不算失敗。
- 清單中不存在的前綴不影響判定。

## 輸出
stdout 依序包含以下區塊（文字模式）：

1. **HEADER**：兩側頂層檔案數、符合命名規則的檔案數、不符合的檔案數、分組數（來源側 / 鏡像側）。
2. **PER-GROUP STATUS**：每個分組一行，格式為：
   ```
   <前綴>  <狀態>  <備註>
   ```
   狀態欄位只能是 `OK`、`OK_MIRROR_ONLY`、`KNOWN`、`FAIL` 之一。
   - `OK`：兩側皆存在、SHA256SUMS 存在且校驗全過、檔數一致。
   - `OK_MIRROR_ONLY`：僅存在於鏡像側，且該組 SHA256SUMS 存在、校驗全過。
   - `KNOWN`：前綴在 known_incomplete.json 清單中，且該組原本會判為 FAIL（缺 SHA256SUMS、校驗不符、檔案缺少）。
   - `FAIL`：缺 SHA256SUMS、校驗不符、檔案缺少（且不在 known 清單中）。
   備註欄說明具體原因（如 `missing SHA256SUMS`、`checksum mismatch`、`only in mirror`、`known: <reason>`）。
3. **NON-CONFORMING**：列出不符合命名規則的檔案數量（不逐一列檔名，除非加 `--verbose`）。
4. **SUMMARY**（最後一行，格式固定）：
   ```
   SUMMARY OK=<n> OK_MIRROR_ONLY=<n> KNOWN=<n> FAIL=<n>
   ```

結束碼：
- `0`：掃描完成（無論是否發現問題）。
- `1`：路徑不存在或不可讀。
- `2`：參數錯誤（含 known_incomplete.json 格式無效）。

## 狀態判定邏輯（依序）
1. 對來源與鏡像各自掃描頂層檔案，依 `--pattern` 分組，取得兩側前綴集合。
2. 對每個前綴（兩側聯集）：
   a. 若前綴在 known_incomplete.json 清單中 → 先標記為 KNOWN 候選。
   b. 檢查該組是否兩側皆存在：
      - 僅存在於鏡像側 → 若 SHA256SUMS 存在且校驗全過 → `OK_MIRROR_ONLY`；否則 → `FAIL`（除非在 known 清單 → `KNOWN`）。
      - 僅存在於來源側 → `FAIL`（除非在 known 清單 → `KNOWN`）。
      - 兩側皆存在 → 檢查 SHA256SUMS 是否存在、校驗是否通過、兩側檔數是否一致：
        - 全部通過 → `OK`。
        - 任一不通過 → `FAIL`（除非在 known 清單 → `KNOWN`）。
3. 不符合命名規則的檔案不進入分組，僅在 HEADER 與 NON-CONFORMING 區塊計數。

## 真實樣本與預期結果

### 樣本 1：預設路徑完整掃描（無 known 清單）

執行：
```
backup-audit --source /home/justin/Downloads --mirror /mnt/backup6tb/downloads_mirror
```

預期輸出包含：
- 來源側 38 組前綴、鏡像側 40 組前綴的計數。
- `m14_4_20261207_174358_` 標記為 `OK_MIRROR_ONLY`（僅鏡像側、有 SHA256SUMS、校驗通過）。
- `m14_4_20261207_174349_` 標記為 `FAIL`（僅鏡像側、缺 SHA256SUMS）。
- 所有 `_ev_` 結尾的組（如 `m15_1_20261207_224028_ev_rehearsal-audit4_20261207_200955_`）標記為 `FAIL`（缺 SHA256SUMS）。
- `m14_2_final_20261207_131423_`、`m14_closure_20261207_192437_`、`m14_3_20261207_135229_`、`m14_3b_20261207_140847_`、`m14_3b_20261207_143111_`、`m14_4_20261207_175007_`、`m14_5_20261207_185530_`、`m14_5_20261207_192448_`、`m14_1_rebuild_20261207_224646_`、`m15_1_20261207_224028_`、`m40b2_rebuild_20261207_224646_`、`agent_tool_backup-audit_20261207_222721_`、`agent_tool_backup-audit_20261207_223840_` 標記為 `OK`。
- 來源側 1106 個不符合命名規則的檔案被回報。
- 最後一行：`SUMMARY OK=13 OK_MIRROR_ONLY=1 KNOWN=0 FAIL=26`。

預期輸出**不包含**：
- `m14_2_final_20261207_131423_` 被標記為 `FAIL`。
- `m14_closure_20261207_192437_` 被標記為 `FAIL`。
- `m14_3_20261207_135229_` 被標記為 `FAIL`。
- `m14_3b_20261207_140847_` 被標記為 `FAIL`。
- `m14_3b_20261207_143111_` 被標記為 `FAIL`。
- `m14_4_20261207_175007_` 被標記為 `FAIL`。
- `m14_5_20261207_185530_` 被標記為 `FAIL`。
- `m14_5_20261207_192448_` 被標記為 `FAIL`。

### 樣本 2：使用 known_incomplete.json 豁免部分 _ev_ 組

執行：
```
backup-audit --source /home/justin/Downloads --mirror /mnt/backup6tb/downloads_mirror --known /home/justin/Downloads/known_incomplete.json
```

假設 `known_incomplete.json` 內容包含 `m15_1_20261207_224028_ev_rehearsal-audit4_20261207_200955_` 與 `agent_tool_backup-audit_20261207_222721_ev_20261207_222240_` 兩個前綴。

預期輸出包含：
- `m15_1_20261207_224028_ev_rehearsal-audit4_20261207_200955_` 標記為 `KNOWN`（非 FAIL）。
- `agent_tool_backup-audit_20261207_222721_ev_20261207_222240_` 標記為 `KNOWN`（非 FAIL）。
- 其餘未列入清單的 `_ev_` 組仍為 `FAIL`。
- `m14_4_20261207_174349_` 仍為 `FAIL`（不在清單中）。
- `m14_4_20261207_174358_` 仍為 `OK_MIRROR_ONLY`。
- 最後一行：`SUMMARY OK=13 OK_MIRROR_ONLY=1 KNOWN=2 FAIL=24`。

### 樣本 3：僅掃描鏡像目錄（自比對）

執行：
```
backup-audit --source /mnt/backup6tb/downloads_mirror --mirror /mnt/backup6tb/downloads_mirror
```

預期輸出包含：
- 40 組前綴的計數（兩側相同目錄）。
- `m14_4_20261207_174349_` 標記為 `FAIL`（缺 SHA256SUMS）。
- 所有 `_ev_` 組標記為 `FAIL`（缺 SHA256SUMS）。
- 無 `OK_MIRROR_ONLY`（同一目錄自比對，不存在僅一側的情況）。
- 最後一行：`SUMMARY OK=13 OK_MIRROR_ONLY=0 KNOWN=0 FAIL=27`。

```json tf_meta
{
  "entry": "tool.py",
  "kind": "audit",
  "resource": "CPU",
  "runtime": "python3",
  "read_paths": ["/home/justin/Downloads", "/mnt/backup6tb/downloads_mirror"],
  "write_paths": [],
  "out_dir": null,
  "network": false,
  "positive_samples": [
    {
      "args": ["--source", "/home/justin/Downloads", "--mirror", "/mnt/backup6tb/downloads_mirror"],
      "expect_rc": 0,
      "expect_contains": [
        "m14_4_20261207_174358_",
        "OK_MIRROR_ONLY",
        "m14_4_20261207_174349_",
        "FAIL",
        "m14_2_final_20261207_131423_",
        "m14_closure_20261207_192437_",
        "m14_3_20261207_135229_",
        "m14_3b_20261207_140847_",
        "m14_3b_20261207_143111_",
        "m14_4_20261207_175007_",
        "m14_5_20261207_185530_",
        "m14_5_20261207_192448_",
        "m14_1_rebuild_20261207_224646_",
        "m15_1_20261207_224028_",
        "m40b2_rebuild_20261207_224646_",
        "agent_tool_backup-audit_20261207_222721_",
        "agent_tool_backup-audit_20261207_223840_",
        "m15_1_20261207_224028_ev_rehearsal-audit4_20261207_200955_",
        "SUMMARY",
        "OK_MIRROR_ONLY",
        "KNOWN",
        "FAIL"
      ]
    },
    {
      "args": ["--source", "/home/justin/Downloads", "--mirror", "/mnt/backup6tb/downloads_mirror", "--known", "/home/justin/Downloads/known_incomplete.json"],
      "expect_rc": 0,
      "expect_contains": [
        "m15_1_20261207_224028_ev_rehearsal-audit4_20261207_200955_",
        "KNOWN",
        "m14_4_20261207_174358_",
        "OK_MIRROR_ONLY",
        "SUMMARY"
      ]
    },
    {
      "args": ["--source", "/mnt/backup6tb/downloads_mirror", "--mirror", "/mnt/backup6tb/downloads_mirror"],
      "expect_rc": 0,
      "expect_contains": [
        "m14_4_20261207_174349_",
        "FAIL",
        "m14_2_final_20261207_131423_",
        "SUMMARY"
      ]
    }
  ],
  "negative_samples": [
    {
      "args": ["--source", "/home/justin/Downloads", "--mirror", "/mnt/backup6tb/downloads_mirror"],
      "expect_rc": 0,
      "expect_not_contains": [
        "m14_2_final_20261207_131423_ FAIL",
        "m14_closure_20261207_192437_ FAIL",
        "m14_3_20261207_135229_ FAIL",
        "m14_3b_20261207_140847_ FAIL",
        "m14_3b_20261207_143111_ FAIL",
        "m14_4_20261207_175007_ FAIL",
        "m14_5_20261207_185530_ FAIL",
        "m14_5_20261207_192448_ FAIL",
        "m14_1_rebuild_20261207_224646_ FAIL",
        "m15_1_20261207_224028_ FAIL",
        "m40b2_rebuild_20261207_224646_ FAIL",
        "agent_tool_backup-audit_20261207_222721_ FAIL",
        "agent_tool_backup-audit_20261207_223840_ FAIL",
        "m14_4_20261207_174358_ FAIL"
      ]
    }
  ]
}
```

## 資源等級
CPU

## 允許讀寫的路徑
讀：`/home/justin/Downloads`、`/mnt/backup6tb/downloads_mirror`（可由 `--source` / `--mirror` 參數覆寫為任意可讀目錄）；`known_incomplete.json`（預設與 tool.py 同目錄，可由 `--known` 覆寫）
寫：無

## 是否需要網路
否
