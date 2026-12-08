# rehearsal-audit 規格

## 用途

唯讀檢查指定目錄中每組平鋪備份（以相同前綴歸組）是否包含 SHA256SUMS 檔案，並逐一校驗其內容；列出缺少 SHA256SUMS 或校驗失敗的組，不做任何寫入或修改。

## 輸入

| 參數 | 說明 | 預設值 |
| :---- | :---- | :---- |
| `--dir DIR` | 要掃描的目錄（可重複使用以指定多個目錄） | `--dir /home/justin/Downloads --dir /mnt/backup6tb/downloads_mirror` |
| `--pattern PATTERN` | 平鋪備份檔名正則（用於歸組前綴） | `^(?P<prefix>.+?)_(?P<date>\d{8})_(?P<time>\d{6})_(?P<name>.+)$` |
| `--sums-filename NAME` | 每組中校驗檔的檔名 | `SHA256SUMS` |
| `--verify` / `--no-verify` | 是否實際執行 sha256sum 校驗（`--no-verify` 僅檢查檔案存在） | `--verify` |
| `--quiet` | 僅輸出異常組，省略正常組 | 關閉（預設列出全部） |

所有路徑均可由 `--dir` 覆寫，不硬編碼。

## 輸出

### stdout 格式（每組一行）

```
[OK]   <prefix>_<date>_<time>  files=<N>  sums=SHA256SUMS  verify=PASS
[MISS] <prefix>_<date>_<time>  files=<N>  sums=NONE
[FAIL] <prefix>_<date>_<time>  files=<N>  sums=SHA256SUMS  verify=FAIL  bad=<M>/<N>
```

- 若使用 `--quiet`，僅輸出 `[MISS]` 與 `[FAIL]` 行。  
- 最後一行摘要：`SUMMARY: total=<G> ok=<O> miss=<M> fail=<F>`

### 結束碼規則

| 結束碼 | 條件 |
| :---- | :---- |
| 0 | 所有組均有 SHA256SUMS 且校驗全過（或 `--no-verify` 下所有組均有 SHA256SUMS） |
| 1 | 至少一組缺少 SHA256SUMS 或校驗失敗 |
| 2 | 指定目錄不存在、不可讀，或參數錯誤 |

## 真實樣本與預期結果

### 樣本 A：掃描兩個真實目錄（預設參數）

掃描 `/home/justin/Downloads`（11 組前綴）與 `/mnt/backup6tb/downloads_mirror`（13 組前綴）。

預期 `[MISS]` 行（缺少 SHA256SUMS）：

- `/home/justin/Downloads` 中：  
  - `m14_1_20261207_011351_`（檔數=2）  
  - `m14_5_20261207_192437_`（檔數=40）  
  - `m40b2_20261122_103808_`（檔數=2）  
- `/mnt/backup6tb/downloads_mirror` 中：  
  - `m14_1_20261207_011351_`（檔數=2）  
  - `m14_4_20261207_174349_`（檔數=29）  
  - `m14_5_20261207_192437_`（檔數=40）  
  - `m40b2_20261122_103808_`（檔數=2）

預期 `[OK]` 行包含（僅列部分）：

- `m14_2_final_20261207_131423_`（檔數=112，兩目錄皆有）  
- `m14_3_20261207_135229_`（檔數=61）  
- `m14_3b_20261207_140847_`（檔數=48）  
- `m14_3b_20261207_143111_`（檔數=111）  
- `m14_4_20261207_175007_`（檔數=83）  
- `m14_5_20261207_185530_`（檔數=84）  
- `m14_5_20261207_192448_`（檔數=112）  
- `m14_closure_20261207_192437_`（檔數=10）  
- `m14_4_20261207_174358_`（檔數=83，僅 mirror 目錄）

預期結束碼：1（存在 MISS 組）。

### 樣本 B：僅掃描 mirror 目錄，`--no-verify`

預期 `[MISS]`：`m14_1_20261207_011351_`、`m14_4_20261207_174349_`、`m14_5_20261207_192437_`、`m40b2_20261122_103808_`（共 4 組）。 預期結束碼：1。

```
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
        "[MISS] m14_1_20261207_011351_",
        "[MISS] m14_5_20261207_192437_",
        "[MISS] m40b2_20261122_103808_",
        "[MISS] m14_4_20261207_174349_",
        "[OK]   m14_2_final_20261207_131423_",
        "[OK]   m14_3_20261207_135229_",
        "[OK]   m14_3b_20261207_140847_",
        "[OK]   m14_3b_20261207_143111_",
        "[OK]   m14_4_20261207_175007_",
        "[OK]   m14_5_20261207_185530_",
        "[OK]   m14_5_20261207_192448_",
        "[OK]   m14_closure_20261207_192437_",
        "SUMMARY:"
      ],
      "expect_not_contains": ["[FAIL]"]
    },
    {
      "args": ["--dir", "/mnt/backup6tb/downloads_mirror", "--no-verify"],
      "expect_rc": 1,
      "expect_contains": [
        "[MISS] m14_1_20261207_011351_",
        "[MISS] m14_4_20261207_174349_",
        "[MISS] m14_5_20261207_192437_",
        "[MISS] m40b2_20261122_103808_",
        "[OK]   m14_2_final_20261207_131423_",
        "[OK]   m14_4_20261207_174358_",
        "[OK]   m14_4_20261207_175007_",
        "SUMMARY:"
      ],
      "expect_not_contains": ["[FAIL]"]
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