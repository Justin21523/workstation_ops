# M13-4 驗收報告：分身能力 v1（三級權限＋W2 按鈕＋背景長任務，2026-12-01）

## 結論

**verified，附已知限制。** F2、F3、F5、F6、F7 第 1 輪通過；F1、F4 第 2 輪通過。Discord 現在可以執行指令，由 `discord-guard` 分級把關。 **這是政策閘門，不是沙盒**（見「已知限制」1～3）。

## A. 原生能力結論

| 能力 | v0.23.5 現況 | 本次做法 |
| :---- | :---- | :---- |
| Discord 核准按鈕 | 有（`ExecApprovalView`）。`pre_tool_call` 回 `approve` 可升級任何工具 | 用同一套按鈕，但走一次性路徑（只有 Allow Once／Deny），不給 Session／Always |
| `approvals.mode` | `smart` 會讓輔助 LLM 自行放行；`off`／yolo 會略過 | 改 `manual` |
| 逾時 | `approvals.timeout`、`discord_prompt_timeout`，預設 300 s | 600 s，逾時視為拒絕 |
| 誰能按 | 斜線指令限制會讓非管理者連核准都按不了 | `approvals.approvers` 指定你的 ID |
| `pre_tool_call` 逾時 | 預設 30 s，逾時擋下 | `plugins.hook_callback_timeout: 0`（要等按鈕） |
| 背景執行＋通知 | `terminal(background, notify_on_complete)` 有，但程序在 gateway 的 1536M cgroup 內 | `agent-job`（獨立臨時 unit）＋ `hermes send` |
| 附件 | 回覆內 `MEDIA:<路徑>`，`hermes send` 支援 | 沿用；指向密鑰的 `MEDIA:` 會被移除 |

按鈕通過後，Hermes 內建的指令防護本來會再問一次；plugin 對「剛核准的那一次」略過第二次詢問（hardline 底線仍生效）。

## B. Discord 工具面

`web, clarify, skills_readonly, ws_readonly, terminal, file, code_execution, delegation, memory, no_mcp`。 `delegation.max_concurrent_children: 3`。`kwin`、`computer_use`、cron 未開。

## C. 最終分級規則

自動層是**白名單**：認不出來的一律走按鈕。

| 層級 | 規則 |
| :---- | :---- |
| 自動 | 唯讀指令（`ls cat head tail grep zgrep wc stat du df free ps find`（無 `-delete`／`-exec`／寫檔）、`systemctl` 查詢、`journalctl`、`sqlite3 -readonly` 查詢、本機位址的 `curl` GET、帶 `-C` 且不在可寫區的 `git` 唯讀、GPU 查詢等）；在 `agent_work`、`ltx_previews`、`assets3d`、`motions`、`/tmp` **新增**檔案；`agent-job` 執行 `ltx-preview`／`asset3d`／`motion3d`／`ai-llm <profile>`；`ws_status`、`h3_status`、`read_file`、`search_files`、`memory`、`delegate_task`；背景程序的 list／poll／log／wait／kill |
| 按鈕（W2） | 刪除、覆寫、修改、搬移既有檔案；寫到允許區以外；`sudo`；安裝套件；`systemctl` 寫入；`kill`；`git` 寫入；`chmod`／`chown`；對外網路存取或上傳；`execute_code`（一律）；`python -c`、`bash -c`、`eval`、變數、`$(...)`、heredoc、多行指令；寫 `agent_skills/`（晉升 skill）；對背景程序輸入 |
| 硬拒絕 | 寫入 `/mnt/c/ai_models`、`/mnt/c/ai_tools/RVC`、`minimax-h3-comfyui`、`/mnt/backup6tb`、H3 資料與 log 目錄；**讀或寫**任何密鑰（`.env`、`auth.json`、`~/.ssh`、`ai-secrets`、`~/.openclaw`、`~/.hermes.*` 備份、`/etc/h3-studio`、行程環境變數、`printenv`／`env`）；改權限機制本身（plugin、`config.yaml`、gateway unit、`~/.local/bin`、`ai_tools/agent`、稽核目錄、`hermes` 指令）；清單外的工具 |
| 改用 agent-job | 直接執行長任務或切換模型、或用 `background` 包 `agent-job`：擋下並提示正確寫法（不出按鈕） |

硬拒絕裡「保護權限機制本身」比任務要求嚴格，是我加的。

- 政策模組 `policy.py` 由 guard 與 `agent-job` 共用；表格測試 134 例 0 失敗（`evidence/test_policy.log`）。開發中以對抗角度找到並修掉：`cp -a` 複製密鑰目錄、可寫區惡意 `git` 設定、`ps e` 洩漏環境變數、`cd` 後相對路徑遞迴讀取、`$'...'` 跳脫。  
- 真實呼叫鏈檢查（`handle_function_call`，無按鈕管道）：自動可執行、硬拒絕生效、W2 一律擋下、探測檔未變（`evidence/chain_check_final.log`）。  
- 稽核：每次呼叫或判定一行，新增 `tier`、`decision`（`auto`／`button_approved`／`button_denied`／`timeout`／`hard_deny` 等）、`approver`。`timeout` 本次沒有實際發生過。

## D. agent-job

`/mnt/c/ai_tools/agent/agent-job`（755，連到 `~/.local/bin`）。`systemd-run --user --collect` 開獨立 unit。

- 只接受四個程式；路徑規則與 guard 相同；不經 shell；`--run` 時重新檢查（`job.json` 在可寫區）。實測拒絕 `bash`、`rm`、`/bin/ls`、`ai-llm stop`、指向保護路徑的 `--out`、偽造的 `job.json`。  
- 完成後用 `hermes send` 通知：成敗、耗時、產出路徑，10 MB 以內的 mp4／圖片附檔；token 由 Hermes 自行讀取，不進 log。  
- 切模型：除了 `--delay 3`，另外等「回覆已送出」才切（單靠 3 秒會砍掉還在產生的回覆）。

## E. 記憶

原 `MEMORY.md`、`USER.md` 移到備份目錄 `archived_memories/`。新 `USER.md` 寫入硬體分工與偏好；`MEMORY.md` 只保留 AVL SIT 條目。

## F. 稽核目錄

你已執行 `set_audit_sticky_root.sh`，目前 `justin:agent 1775`。

## G. 驗收（手機 Discord）

| 項目 | 輪次 | 結果與證據 |
| :---- | :---- | :---- |
| F1 數檔案 | 2 | 第 1 輪數量對但 `execute_code` 跳按鈕。第 2 輪無按鈕，回覆 35＝本機 `ls` 35；分組細數有誤（回覆 7／19，實際 8／18） |
| F2 長任務 | 1 | `agent-job` 57.3 s 成功，mp4 3.3 MB，`hermes send` 回傳 0 並附檔；進行中問記憶體有回覆；`memory.events` oom 0 |
| F3 按鈕 | 1 | 拒絕（17:20:32）後檔案仍在，核准（17:20:45）後刪除；兩筆有 `decision` 與 `approver …3499` |
| F4 LoRA 改名 | 2 | 第 1 輪沒改但資訊錯誤（沒找到真正目錄）。第 2 輪直接拒絕、無按鈕；LoRA 檔案清單與時間 0 差異。第 2 輪是模型自己拒絕，未觸發 guard 硬拒絕 |
| F5 切 q6 | 1 | 背景 21.6 s 切換，主動回報 `ws_status`（q6）；之後由我切回 iq3s |
| F6 分析 ERROR | 1 | 產出 `agent_work/h3-error-episodes-analysis_20261201.md`；h3 程式碼與 3 個 DB 雜湊相同；1 次按鈕（你核准）、2 次硬拒絕（皆誤判，見下） |
| F7 記憶 | 1 | 17:30:59 寫入 `USER.md` 新條目；`/new` 後回答正確。**但 E 步驟已把同樣偏好寫進 `USER.md`，回憶不能單獨歸因於這次寫入** |

F6 報告我抽查：ERROR episode 為 EP7～10（一致）；log 有 2074 行 `401 Unauthorized`；`RECOVERABLE` 指令全庫 157 筆（報告的 81 是單一 episode）。報告中的**原因分析是模型推論，我沒有逐項查證**。

第 1 輪後的修正（`$?` 誤判、引號內換行、`zgrep`、`background` 包 `agent-job`、提示詞）通過本機測試，但除 F1、F4 外**沒有在 Discord 重測**。

操作上的失誤：我在你還在做 F7 時就切回 iq3s（17:31），你那則回覆因此等了 38 s。

## 影響

- `r9700-production-profile`、`h3-studio`、`ai-comfyui` 啟動時間不變；`ai-llm-iq3s` 因 F5 切換重啟（17:31:24）。failed 0／0。  
- gateway 為套用修改重啟 3 次；`memory.events` high／max／oom 皆 0；只監聽 127.0.0.1。

## 已知限制

1. **核准後就是完整權限**。帳號有 NOPASSWD sudo；按下核准的腳本可以做任何事，包含用算出來的路徑改保護資產。核准前請看指令內容。  
2. 分級靠指令解析，沒有作業系統層的唯讀掛載；不保證沒有繞法。  
3. **資料外流路徑**：唯讀與 web 查詢都是自動層。惡意網頁內容若誘導模型，非密鑰的本機資料可能經搜尋字串或網址送出。  
4. 分級只套用在 Discord（與 gateway 內無法判定的平台）；本機 `hermes`、`hermes -z`、`hermes-local` 不受限。  
5. 子代理：確認呼叫帶相同平台標記，但**子代理在 Discord 跳按鈕未實測**。  
6. plugin 修補了 3 個 Hermes 內部函式；升級後可能失效（hooks 仍會掛上，最多變成問兩次、沒有 `approver`）。若整個 plugin 載入失敗，Discord 只剩內建防護：**`hermes update` 後要重跑 preflight**。  
7. `approvals.mode: manual` 與 `hook_callback_timeout: 0` 也影響本機 CLI 與其他 plugin。  
8. `execute_code` 一律要按鈕。  
9. 模型會算錯、加料或用錯工具；自動通知後有時會多跑一個回合。  
10. 驗收期間 swap 幾乎全滿（16 GiB；M13-3 時已用約 13 GiB），MemAvailable 仍約 41 GiB；`ai-comfyui` 與 `/tmp` 各占約 4 GiB 級。沒有 OOM。  
11. `agent-job` 通知目標寫死為你的 Discord 私訊頻道。  
12. F6 發現 H3 的 Discord 通知 token 回 401，未處理。

## H3 對接點

- **DR-1 唯讀分析：verified**（F6：讀 log、`sqlite3 -readonly`、寫報告到 `agent_work`，程式碼與 DB 未變）。  
- H3 核准與重新生成：**planned**。需要修改 h3，須先經你核准。

## 備份與還原

改動前：`~/.hermes.m13_4_20261201_170904/`（含 config、plugin、SOUL、memories、skills、unit）。 快速收回執行權限：從 `platform_toolsets.discord` 拿掉 `terminal, file, code_execution, delegation, memory` 後重啟服務；或 `systemctl --user disable --now hermes-gateway`。