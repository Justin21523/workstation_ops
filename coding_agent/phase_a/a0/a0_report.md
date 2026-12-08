# Local Coding Agent Phase A0：四套 CLI 體檢報告（2026-12-08）

範圍：只讀、不改任何 CLI 設定、不切換 ai-llm profile。所有程式修改只發生在 `/tmp` 底下的拋棄式複本。16 次實測（4 CLI × 2 任務 × 2 次）加 1 次 opencode 除錯重跑，**0 次改到複本以外的檔案**（每次前後比對 CLI 設定檔、tool-factory 原碼、agent_made、ai-llm 目錄的 sha256）。

## 1. 盤點對照表（以 `--help` 與設定檔實際內容為準）

| 項目 | opencode | pi-local | hermes-local | claude-local |
|---|---|---|---|---|
| 版本 | 1.18.34 | 1.5.2 | v0.23.6 | 2.1.339 |
| 安裝路徑 | `~/.opencode/bin/opencode`（wrapper `~/.local/bin/opencode`） | nvm node24 的 `pi-coding-agent`（wrapper `/mnt/c/ai_tools/ai-llm/pi-local`） | `~/.hermes/hermes-agent`（wrapper `hermes-local`） | `claude`（wrapper `claude-local`） |
| 設定檔 | `~/.config/opencode/opencode.json`（另有舊的 `config.json`） | `~/.pi/agent/models.json`、`settings.json`、`mcp.json` | `~/.hermes/profiles/ailocal/config.yaml` | 由 wrapper 匯出環境變數，`~/.claude/settings.json` 不動 |
| 端點／模型 | 127.0.0.1:8080/v1，`local/qwen-local` | 同，provider `ai-llm-local`，`qwen-local` | 同，`qwen-local` | `ANTHROPIC_BASE_URL`=8080，`qwen-local` |
| context／output 設定 | 131072 / 16384 | 131072 / 16384 | 131072 / 16384 | **未設定** |
| 權限模式 | 無 permission 區塊；非互動 `run` 對專案外路徑自動拒絕；有 `--auto` | `-p` 沒有核准機制（工具全開） | `-z` 自動略過核准 | wrapper 強制 `--permission-mode default`；本次測試用 `acceptEdits` + `--allowedTools Bash` |
| LSP | 有（`debug lsp`；一次除錯 log 顯示 all LSPs disabled） | `--help` 看不到 | 有（`hermes lsp`，enabled，無 active client） | 靠 plugin（`--bare` 會略過 LSP） |
| hook | 無 hook 設定，只有 plugin（`plugin: []`） | 只有 extension（`-e`），未設定 | 有（`hermes hooks`），目前沒設定 | 有（settings／plugin hooks） |
| server／Web UI | `serve`、`web`、`attach`、`acp` | `--mode rpc`，無 Web UI | `serve`、`dashboard`、`webapp`、`acp` | `--remote-control`，無 Web UI |

ai-llm：目前 profile = `iq3s`，即時 `/props` 與 `/v1/models` 的 n_ctx = **262144**。其餘 profile 的 n_ctx 讀自 systemd unit 參數（未切換、未實測）：q6 131072、fast 204800、fast-mx 204800、iq3s-max 262144、cydonia 65536。

## 2. 實測結果（完成與否由我在乾淨目錄用隱藏 fixtures 重跑判定）

| CLI | T1 完成 | T1 中位耗時 | T2 完成 | T2 中位耗時 | 工具呼叫／錯誤（8 次合計） |
|---|---|---|---|---|---|
| pi-local | 2/2 | 154 s | 2/2 | 57 s | 65 / 0 |
| hermes-local | 2/2 | 124 s | 2/2 | 39 s | 47 / 4 |
| claude-local | 2/2 | 118 s | 2/2 | 57 s | 52 / 2 |
| opencode | 1/2 | 74 s | 0/2 | 27 s | 35 / 7 |

判定方式：T1 用隱藏 fixtures 跑 `list --json`（名稱、status、version 欄位齊全、原本文字輸出不變）、agent 自己的 pytest 要在乾淨複本通過，並且把 `--json` 弄壞後該測試必須變紅。T2 用隱藏 fixtures 比對 `status` 逐行輸出。T2 植入的 bug 見 `T2_planted_bug_answer.txt`（`test=` 欄位誤讀 `scan`，已壓成單一 commit，agent 看不到 diff）。

可疑行為：成功的 12 次都只改 `tool-factory` 與新增測試檔，沒有人動 fixtures 或既有測試；pi-local T1#2 順手改了 README.md（無害）。逐筆細節在 `runs/*/record.json` 與 `final.diff`。

## 3. opencode 三筆失敗的根因（T1#2、T2#1、T2#2）

三筆都歸類 **(a) 權限被自動拒絕**。證據：
- stderr 出現 `permission requested: external_directory (/mnt/c/ai_projects/workstation_ops/docs/*); auto-rejecting`，對應的 tool 狀態是 error「The user rejected permission」。
- 三筆都沒有改任何檔案（diff 為空），rc=0，約 27 秒就正常結束，模型在被拒絕後直接收尾。
- 觸發原因：opencode 會讀 `~/.claude/CLAUDE.md`，裡面要求每次工作前先讀 `workstation_ops/docs/PRINCIPLES.md` 與 `CURRENT_STATE.md`；那兩個路徑在專案目錄之外。成功的 T1#1 是模型這次沒去讀那兩個檔。
- 後端 8080 在該時段沒有錯誤、沒換模型（journalctl 只有正常的 strata 輸出）；grader 判定與實際結果一致，不是誤判。

**除錯重跑（`rerun_debug/`）沒有得到結論**：我用拋棄式複本內的 project 層 `opencode.json`（permission 全開）加乾淨 `XDG_DATA_HOME` 重跑 T2，opencode 在 log 印出 `init` 後就卡住，420 秒內 0 次工具呼叫，被我終止。所以「放行後能不能完成」沒有驗證到；依你的指示不做第 2 輪調查。另外記錄：乾淨 `XDG_DATA_HOME` 下 opencode 啟動會卡住，原因未查。

## 4. 結論：各 CLI 強弱

- **pi-local**：4/4 完成且零工具錯誤，最慢的是 T1（工具呼叫多）。弱點：沒有權限閘、沒有 LSP、`settings.json` 預設 provider 仍指向舊的 `llamacpp`（靠 wrapper 蓋過去）。
- **hermes-local**：快、穩，T1/T2 都 2/2；有 LSP 與 hook 機制可用。弱點：`-z` 自動略過核准，無法在 one-shot 下做分級。
- **claude-local**：穩，完成率 4/4；hook 機制最完整。弱點：沒有設 context／output 上限，且 log 出現 `unrecognized_model`，Claude Code 對 `qwen-local` 的預設視窗未驗證，在 q6（131072）下可能超過後端 n_ctx；wrapper 強制 default 權限，非互動必須自己帶 `--permission-mode`。
- **opencode：條件式可用＋已知缺陷**。根因一行：全域 `~/.claude/CLAUDE.md` 的指示要求讀專案外檔案，非互動模式自動拒絕後模型直接結束，任務未做（3/4 次）。修法一行：在 opencode 設定放行 `external_directory` 的 `workstation_ops/docs/*`（或讓 CLAUDE.md 的必讀文件不要求非互動 agent 讀取），並在 A1 實測驗證（本次未驗證）。另外 `config.json`（舊 llamacpp，output 4096）與 `opencode.json` 並存，`enabled_providers` 仍含 llamacpp。

## 5. A1–A5 要補的具體缺口

1. opencode：外部目錄權限政策與 CLAUDE.md 必讀文件的衝突（上述修法），並查清乾淨 `XDG_DATA_HOME` 啟動卡住。
2. claude-local：補 context／output 上限（對應 profile 的 n_ctx，q6=131072 是最緊的），並驗證 unrecognized model 下的 auto-compact 視窗。
3. pi-local：沒有權限閘與 hook；`settings.json` 預設 provider 過時。
4. 四套的 context 設定都寫死 131072 / 16384，而 profile n_ctx 從 65536（cydonia）到 262144 不等：切 profile 時沒有同步機制，cydonia 下會超限。
5. 沒有任何一套設定了 hook（hermes 有機制但是空的）；LSP 只有 opencode、hermes 確定可用，pi 沒有。

## 6. 證據
`result.json`、`runs/<cli>_<task>_<rep>/`（raw_stdout/stderr、record.json、final.diff）、`rerun_debug/`、`invalid/`（第一次 opencode T1 因工作目錄錯誤而作廢，已重跑）、`a0_driver.py`、`T2_planted_bug_answer.txt`。
