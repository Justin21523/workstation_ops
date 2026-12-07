# rehearsal-audit4 規格

## 用途

唯讀掃描指定目錄中的平鋪備份組（依命名前綴分組），檢查每組是否含有 SHA256SUMS 檔案並執行校驗，列出缺少 SHA256SUMS 或校驗失敗的組。不修改任何檔案。

## 輸入

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--path` (可重複) | 要掃描的目錄路徑 | `/home/justin/Downloads` 與 `/mnt/backup6tb/downloads_mirror` |
| `--pattern` | 平鋪備份命名 regex（預設 `^(.+?)_(\d{8})_(\d{6})_(.+)$`） | 見左 |
| `--quiet` | 僅輸出有問題的組，省略通過組的逐筆記錄 | 關閉 |

所有路徑均可由 `--path` 覆寫；未指定時使用上述兩個預設目錄。

## 輸出

**stdout**（每組一行，依路徑→前綴排序）：

```
[MISSING] <路徑>  <前綴>  SHA256SUMS 不存在
[FAIL]    <路徑>  <前綴>  校驗失敗: <檔名> (期望 <hash> 實際 <hash>)
[OK]      <路徑>  <前綴>  <N> 檔校驗通過
```

- 若 `--quiet`，僅輸出 `[MISSING]` 與 `[FAIL]` 行。
- 最後一行摘要：`SUMMARY: <總組數> 組，<通過> 通過，<缺SHA256SUMS> 缺SHA256SUMS，<校驗失敗> 校驗失敗`

**結束碼**：
- `0`：所有組均有 SHA256SUMS 且校驗全過。
- `1`：至少一組缺少 SHA256SUMS 或校驗失敗。
- `2`：路徑不存在或無權限讀取。

## 真實樣本與預期結果

**樣本 1**：掃描兩個預設目錄。

- `/home/justin/Downloads` 中缺少 SHA256SUMS 的組：`m14_1_20261207_011351_`、`m14_5_20261207_192437_`、`m40b2_20261122_103808_`。
- `/mnt/backup6tb/downloads_mirror` 中缺少 SHA256SUMS 的組：`m14_1_20261207_011351_`、`m14_4_20261207_174349_`、`m14_5_20261207_192437_`、`m40b2_20261122_103808_`。
- 已含 SHA256SUMS 的組（如 `m14_2_final_20261207_131423_`、`m14_3_20261207_135229_`、`m14_closure_20261207_192437_`）若校驗通過則不應出現在 `[MISSING]`/`[FAIL]` 行中。

預期結束碼為 `1`（存在缺 SHA256SUMS 的組）。

```json tf_meta
{
  "entry": "tool.py",
  "resource": "CPU",
  "read_paths": ["/home/justin/Downloads", "/mnt/backup6tb/downloads_mirror"],
  "write_paths": [],
  "network": false,
  "samples": [
    {
      "args": ["--path", "/home/justin/Downloads", "--path", "/mnt/backup6tb/downloads_mirror"],
      "expect_rc": 1,
      "expect_contains": [
        "m14_1_20261207_011351_",
        "m40b2_20261122_103808_",
        "m14_5_20261207_192437_",
        "m14_4_20261207_174349_",
        "SHA256SUMS",
        "MISSING"
      ],
      "expect_not_contains": [
        "m14_2_final_20261207_131423_",
        "m14_3_20261207_135229_",
        "m14_closure_20261207_192437_"
      ]
    }
  ]
}
```

## 資源等級

CPU

## 允許讀寫的路徑

讀：`/home/justin/Downloads`、`/mnt/backup6tb/downloads_mirror`（可由 `--path` 覆寫）
寫：無

## 是否需要網路

否
