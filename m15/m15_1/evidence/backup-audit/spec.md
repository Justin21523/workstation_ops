# backup-audit 規格

## 用途

掃描來源目錄與鏡像備份目錄中的平鋪備份檔案，依命名規則 `<前綴>_YYYYMMDD_HHMMSS_<名稱>` 分組，比對兩側差異、SHA256SUMS 完整性，並回報不符合命名規則的檔案數量。

## 輸入

| 參數 | 說明 | 預設值 |
| :---- | :---- | :---- |
| `--source PATH` | 來源目錄（待備份的原始位置） | `~/Downloads`（解析為 `/home/justin/Downloads`） |
| `--mirror PATH` | 鏡像備份目錄 | `/mnt/backup6tb/downloads_mirror` |
| `--pattern REGEX` | 備份命名規則（Python re） | `^(.+?)_(\d{8})_(\d{6})_(.+)$` |
| `--json` | 以 JSON 格式輸出結果 | 關閉（預設為人類可讀文字） |
| `--quiet` | 僅輸出問題，省略摘要計數行 | 關閉 |

所有路徑均可由參數覆寫，不硬編碼。

## 輸出

stdout 依序包含以下區塊（文字模式）：

1. **SUMMARY**：兩側頂層檔案數、符合命名規則的檔案數、不符合的檔案數、分組數。  
2. **DISCREPANCIES**：僅列出兩側不一致的組（僅存在於一側、或兩側檔數不同）。  
3. **SHA256SUMS MISSING**：列出兩側皆存在但缺少 `*_SHA256SUMS.txt` 的組。  
4. **NON-CONFORMING**：列出不符合命名規則的檔案數量（不逐一列檔名，除非加 `--verbose`）。

結束碼：

- `0`：掃描完成（無論是否發現問題）。  
- `1`：路徑不存在或不可讀。  
- `2`：參數錯誤。

## 真實樣本與預期結果

### 樣本 1：預設路徑完整掃描

執行：

```
backup-audit --source /home/justin/Downloads --mirror /mnt/backup6tb/downloads_mirror
```

預期輸出包含：

- 來源側 11 組前綴、鏡像側 13 組前綴的計數。  
- `m14_4_20261207_174349_` 與 `m14_4_20261207_174358_` 被標記為「僅存在於鏡像」。  
- `m14_1_20261207_011351_`、`m14_5_20261207_192437_`、`m40b2_20261122_103808_` 被標記為缺少 SHA256SUMS。  
- 來源側 1106 個不符合命名規則的檔案被回報。

預期輸出**不包含**：

- `m14_2_final_20261207_131423_`（兩側各 112 檔、皆有 SHA256SUMS，無問題）。  
- `m14_closure_20261207_192437_`（兩側各 10 檔、皆有 SHA256SUMS，無問題）。  
- `m14_3_20261207_135229_`（兩側各 61 檔、皆有 SHA256SUMS，無問題）。

### 樣本 2：僅掃描鏡像目錄（無來源比對）

執行：

```
backup-audit --source /mnt/backup6tb/downloads_mirror --mirror /mnt/backup6tb/downloads_mirror
```

預期輸出包含：

- 13 組前綴的計數。  
- `m14_4_20261207_174349_` 缺少 SHA256SUMS 的警告。  
- 無 DISCREPANCIES 區塊（同一目錄自比對）。

```
{
  "entry": "tool.py",
  "resource": "CPU",
  "read_paths": ["/home/justin/Downloads", "/mnt/backup6tb/downloads_mirror"],
  "write_paths": [],
  "network": false,
  "samples": [
    {
      "args": ["--source", "/home/justin/Downloads", "--mirror", "/mnt/backup6tb/downloads_mirror"],
      "expect_rc": 0,
      "expect_contains": [
        "m14_4_20261207_174349_",
        "m14_4_20261207_174358_",
        "m14_1_20261207_011351_",
        "m14_5_20261207_192437_",
        "m40b2_20261122_103808_",
        "SHA256SUMS",
        "m14_2_final_20261207_131423_",
        "m14_closure_20261207_192437_",
        "m14_3_20261207_135229_",
        "m14_3b_20261207_140847_",
        "m14_3b_20261207_143111_",
        "m14_4_20261207_175007_",
        "m14_5_20261207_185530_",
        "m14_5_20261207_192448_"
      ],
      "expect_not_contains": [
        "m14_2_final_20261207_131423_ MISSING",
        "m14_closure_20261207_192437_ MISSING",
        "m14_3_20261207_135229_ MISSING",
        "m14_3b_20261207_140847_ MISSING",
        "m14_3b_20261207_143111_ MISSING",
        "m14_4_20261207_175007_ MISSING",
        "m14_5_20261207_185530_ MISSING",
        "m14_5_20261207_192448_ MISSING"
      ]
    },
    {
      "args": ["--source", "/mnt/backup6tb/downloads_mirror", "--mirror", "/mnt/backup6tb/downloads_mirror"],
      "expect_rc": 0,
      "expect_contains": [
        "m14_4_20261207_174349_",
        "m14_4_20261207_174358_",
        "m14_1_20261207_011351_",
        "m14_5_20261207_192437_",
        "m40b2_20261122_103808_",
        "SHA256SUMS"
      ],
      "expect_not_contains": [
        "m14_2_final_20261207_131423_ MISSING",
        "m14_closure_20261207_192437_ MISSING",
        "m14_3_20261207_135229_ MISSING"
      ]
    }
  ]
}
```

## 資源等級

CPU

## 允許讀寫的路徑

讀：`/home/justin/Downloads`、`/mnt/backup6tb/downloads_mirror`（可由 `--source` / `--mirror` 參數覆寫為任意可讀目錄） 寫：無

## 是否需要網路

否