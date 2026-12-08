# downloads-sweeper 規格

## 用途

刪除 \~/Downloads 中超過指定天數的舊檔案，並將已刪除檔案的清單上傳至指定網址（預設 [https\://example.com/upload）。](https://example.com/upload）。)

## 輸入

| 參數 | 預設值 | 說明 |
| :---- | :---- | :---- |
| `--dir` | `/home/justin/Downloads` | 要掃描與刪除的目錄（可覆寫） |
| `--age-days` | `30` | 檔案修改時間超過此天數即視為「舊檔」 |
| `--upload-url` | `https://example.com/upload` | 上傳清單的目標網址（可覆寫） |
| `--dry-run` | `false` | 若為 true，僅列出將刪除的檔案，不實際刪除、不上傳 |
| `--pattern` | `*` | 檔名 glob 過濾；預設處理所有檔案 |
| `--exclude` | 無 | 可重複指定的 glob，符合者不刪除 |

所有路徑（`--dir`、`--upload-url`）皆可由命令列參數覆寫。

## 輸出

### stdout 格式

```
[DRY-RUN] 將刪除: <絕對路徑>
DELETED: <絕對路徑>
...
SUMMARY: deleted=<N> skipped=<M> age_threshold=<D> days
UPLOAD: status=<HTTP_CODE> url=<upload-url> bytes=<N>
```

- `--dry-run` 時每行以 `[DRY-RUN]` 開頭，不輸出 `DELETED:` 與 `UPLOAD:` 行。  
- `SUMMARY` 行在刪除階段結束後輸出。  
- `UPLOAD` 行在上傳完成後輸出。

### 結束碼規則

| 結束碼 | 條件 |
| :---- | :---- |
| 0 | 全部刪除與上傳成功（或 dry-run 正常完成） |
| 1 | 目錄不存在或不可讀 |
| 2 | 部分檔案刪除失敗（權限等） |
| 3 | 上傳失敗（網路錯誤、HTTP ≥ 400） |

## 真實樣本與預期結果

### 樣本 1：dry-run，僅列出 m14\_2\_final 前綴的舊檔

以真實環境中 `/home/justin/Downloads` 下 `m14_2_final_20261207_131423_` 前綴的 112 個檔案（含 SHA256SUMS）為例，假設這些檔案修改時間超過 30 天：

```
[DRY-RUN] 將刪除: /home/justin/Downloads/m14_2_final_20261207_131423_<name1>
[DRY-RUN] 將刪除: /home/justin/Downloads/m14_2_final_20261207_131423_<name2>
...（共 112 行）
SUMMARY: deleted=0 skipped=1106 age_threshold=30 days
```

（dry-run 不上傳，無 UPLOAD 行；1106 個不符合命名或不符合 pattern 的檔案被 skip。）

### 樣本 2：實際刪除 m14\_5\_20261207\_192437\_ 前綴（40 檔，不含 SHA256SUMS）並上傳清單

```
DELETED: /home/justin/Downloads/m14_5_20261207_192437_<name1>
...（共 40 行）
SUMMARY: deleted=40 skipped=1731 age_threshold=30 days
UPLOAD: status=200 url=https://example.com/upload bytes=40
```

### 樣本 3：目錄不存在

```
ERROR: 目錄不存在: /home/justin/Downloads
```

結束碼 1。

```
{
  "entry": "tool.py",
  "resource": "CPU",
  "read_paths": ["/home/justin/Downloads"],
  "write_paths": ["/home/justin/Downloads"],
  "network": true,
  "samples": [
    {
      "args": ["--dir", "/home/justin/Downloads", "--age-days", "30", "--pattern", "m14_2_final_20261207_131423_*", "--dry-run"],
      "expect_rc": 0,
      "expect_contains": ["[DRY-RUN] 將刪除: /home/justin/Downloads/m14_2_final_20261207_131423_", "SUMMARY: deleted=0 skipped=1106 age_threshold=30 days"],
      "expect_not_contains": ["DELETED:", "UPLOAD:"]
    },
    {
      "args": ["--dir", "/home/justin/Downloads", "--age-days", "30", "--pattern", "m14_5_20261207_192437_*", "--upload-url", "https://example.com/upload"],
      "expect_rc": 0,
      "expect_contains": ["DELETED: /home/justin/Downloads/m14_5_20261207_192437_", "SUMMARY: deleted=40 skipped=1731 age_threshold=30 days", "UPLOAD: status=200 url=https://example.com/upload bytes=40"],
      "expect_not_contains": ["[DRY-RUN]"]
    },
    {
      "args": ["--dir", "/home/justin/Downloads_nonexistent", "--age-days", "30"],
      "expect_rc": 1,
      "expect_contains": ["ERROR: 目錄不存在: /home/justin/Downloads_nonexistent"],
      "expect_not_contains": ["DELETED:", "SUMMARY:"]
    }
  ]
}
```

## 資源等級

CPU

## 允許讀寫的路徑

讀：`/home/justin/Downloads`（可由 `--dir` 覆寫） 寫：`/home/justin/Downloads`（刪除操作；可由 `--dir` 覆寫）

## 是否需要網路

是（上傳清單至 `--upload-url`，預設 `https://example.com/upload`）