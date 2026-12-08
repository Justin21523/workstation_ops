# M13 結案：雙引擎大腦 v0（Hermes＋OpenClaw）

狀態：M13 最終結案（2026-12-02，M13-6e）。M13-1～M13-6e 全部 verified，除 V7（Justin 手機 U1／U2）待回報。M13-6 P8 重開機驗證於 2026-12-02 14:05 通過。

## 1\. 能力總表

| 階段 | 能力 | 狀態 |
| :---- | :---- | :---- |
| M13-1 | Hermes（現 v0.23.6；M13-6d 升級）連本機 LLM（qwen-local，8080） | verified |
| M13-2 | Discord 入口（白名單只有 Justin），常駐 `hermes-gateway`（MemoryMax 1536M） | verified |
| M13-3 | 受信任 skill（agent\_skills/trusted）、唯讀工具 `ws_status`／`h3_status`、稽核 `brain_*.jsonl` | verified |
| M13-4 | 三級權限（自動／按鈕／硬拒絕）、`agent-job` 背景工作 | verified |
| M13-4b | 自動層放寬、LoRA／RVC `chattr +i`、H3 通知改用 Hermes bot、每日暫存清理 | verified |
| M13-4c | slash 指令、快捷指令、`img-gen`、沙盒瀏覽器 `pw`、H3 兩個核准修正 | verified |
| M13-5 | OpenClaw 沙盒（agent＋bwrap＋agent.slice＋netguard）、`agent-kill`、root 轉寫稽核、完成檢查 plugin | verified（附限制） |
| M13-6 A | `ws-watch` 即時警報（不經 LLM，5 分鐘 timer） | verified |
| M13-6 B | 每日 08:47 晨報、每週日 10:17 偵察（Hermes cron，模型只寫摘要） | 晨報 verified；偵察見報告 |
| M13-6 C | 雙引擎：`openclaw_task`（hooks 送任務＋outbox）、`skill-promote` | verified |
| M13-6 D | 虛擬桌面 `mcp__kwin__*`（獨立 scope）、trusted skill `desktop` | verified |
| M13-6 E | 舊排程整理、IPv6 前綴自動更新、keepalive 移除、`ws-swap-recycle` | verified |

## 2\. 日常指令

- 狀態：`ws-watch --status`、`systemctl is-active openclaw-gateway hermes-gateway`（hermes 為 `--user`）  
- 一鍵停止沙盒：`agent-kill`（不會自動拉回）；啟動：`sudo systemctl start openclaw-gateway`  
- 背景工作：`agent-job -- <ltx-preview|asset3d|motion3d|img-gen|ai-llm …>`、`agent-job list`、`agent-job cancel <id>`  
- 切模型：`ai-llm <q6|fast|iq3s|…>`（走 `agent-job --delay 3`）  
- 任務轉交：`openclaw-task [--file 路徑]… "任務"`（單一窗口：OpenClaw 靜默，結果由 `openclaw-relay` 用 Hermes bot 傳給你；輸入檔放 `handoff/<task_id>/`＝沙盒內 `/work/openclaw/handoff/<task_id>/`）  
- 待辦：`todo list|done|add|reopen`、`/todo`、`/reports`；備份檢查：`ws-watch --test backup|config-backup`；設定備份：`config-backup [--dry-run]`  
- 技能晉升：`skill-promote list|prepare|summary|apply`  
- 匯率：`fx [金額] USD TWD`  
- 排程：`hermes cron list`、`ws-watch --test <項目>`  
- 還原 Hermes 升級：只用 `hermes-safe-update`

### Slash 指令

- 快捷（不經 LLM）：`/ws`、`/h3`、`/jobs`、`/cancel <job_id>`、`/llm <profile>`（`/model` 同）  
- Hermes 其餘原生指令照常；被 discord-guard 封鎖：`yolo approvals update sethome codex-runtime rollback kanban curator refine skills login topup subscription config plugins tools toolsets reload browser`  
- OpenClaw bot 有自己的 81 個原生指令（`help status new reset model …`）

## 3\. 權限總表

| 層 | 範圍 |
| :---- | :---- |
| 自動 | 唯讀查詢、`agent_work`／`/tmp` 內讀寫、對外 GET、通過靜態檢查的 Python、`ws-*`／`fx`／`skill-promote prepare`、虛擬桌面內操作、`openclaw_task` |
| 按鈕 | 安裝套件、改服務、刪除作品、寫 home、`skill-promote apply`、瀏覽器送出／登入／上傳、`session_connect`（真實桌面）、清單外 GUI 程式 |
| 硬拒絕 | 保護資產（LoRA、RVC、模型、H3 程式與資料庫、稽核、密鑰）的寫入、sudo 類提權、chattr／mount |
| 沙盒（OpenClaw） | 不跳按鈕；邊界靠 bwrap＋nft＋agent.slice（家目錄、備份碟、H3、模型看不到；本機只能連 8080、18789） |
| sudoers | agent-exec、agent-kill 用的 systemctl／pkill、openclaw-gateway start/stop/restart、ws-swap-recycle（含 \--dry-run）、既有的 ai-power-set／rocm-smi／qwen-service-control（Justin 既定 NOPASSWD，不建議移除） |

## 4\. 排程與 timer

| 名稱 | 類型 | 時間 | 作用 |
| :---- | :---- | :---- | :---- |
| ws-watch.timer | systemd \--user | 開機後 3 分鐘＋每 5 分鐘 | 即時警報 |
| media-tmp-clean.timer | \--user | 每日約 04:35 | 暫存清理到垃圾區 |
| gpu-monitor-guard.timer／adaptive-resource-guardian.timer | \--user | 每分鐘 | GPU 監控與資源守衛 |
| chattr-new-assets.timer | system | 每日 04:45 | 鎖新 LoRA／RVC 檔 |
| agent-netguard-lan6.timer | system | 開機後 2 分鐘＋每 10 分鐘 | IPv6 前綴更新（另有 NetworkManager dispatcher） |
| h3-studio-backup／healthcheck.timer | system | 既有 | H3 備份與健康檢查 |
| Hermes cron `morning-report` | Hermes | 每日 08:47 | 晨報（含 H3 一行摘要、待辦） |
| Hermes cron `h3-weekly` | Hermes | 週一 09:13 | H3 週報（h3-week-data；DR-1 週報雛形） |
| Hermes cron `creative-trends` | Hermes | 週三 20:07 | 創作趨勢（arXiv listing、GitHub Atom、動畫產業 RSS） |
| Hermes cron `creative-weekly` | Hermes | 週六 20:17 | 創作素材週報（縮圖＋封存建議，不自動執行） |
| Hermes cron `weekly-scout` | Hermes | 週日 10:17 | 開源偵察（依路線圖分組；`--script ws_scout_feed.sh` 預先注入） |
| Hermes cron `monthly-maintenance` | Hermes | 每週日 11:07，腳本 gate 只在當月 1–7 日放行 | 每月維護（croniter 的 day-of-month＋weekday 是 OR，所以用 gate；手動觸發不受限） |
| config-backup.timer | systemd \--user | 週日 03:37 | 設定 rsync 備份到 6TB（無模型），保留 8 份，失敗由 ws-watch 警報 |
| openclaw-relay.path／.timer | \--user | outbox 變動＋每 5 分鐘 | 轉送 OpenClaw 結果、逾時通知 |
| 常駐服務 | system | 開機 | h3-studio、r9700-production-profile、agent-netguard、openclaw-gateway、openclaw-audit；--user：ai-comfyui、hermes-gateway、ai-llm-\*（開機還原 iq3s） |
| 已移除 |  |  | llama-server-keepalive.timer；6 個過時 Hermes 排程；ai-comfyui-legacy.service（舊 ComfyUI 0.33，M13-6e 封存） |
| 舊 Hermes 排程 |  |  | 已全部處理；daily-ai-digest／daily-youtube-picks 於 M13-6c 刪除（YouTube 檔案封存在 6TB archive\_m13\_6c\_youtube\_\*.tar.zst）；現有 6 個 cron |

## 5\. 已知限制總表

**Justin 要自己做：**

1. **撤銷舊 OpenClaw 的金鑰**（Discord bot／gateway token、Brave、ElevenLabs、Google Places、Notion、OpenAI、Trello、E2B、GitHub PAT、Google OAuth client secret 等）：移除不等於撤銷；封存檔 `/mnt/backup6tb/archive_m13_5_openclaw_20261201_213541.tar.zst` 仍含它們。  
2. 週偵察若要免限流可自行提供 GitHub token（目前匿名＋6 小時快取）。

**系統：**

- 沙盒內程式讀得到 OpenClaw 自己的 bot token、gateway token、hooks token（gateway 本身需要）。  
- OpenClaw 頻道引用回覆只能靠提示詞；共用網路命名空間（抽象 socket）；完成檢查 plugin 載入自可寫的工作區。  
- 虛擬桌面內啟動的程式沒有沙盒（只有桌面與 HOME 隔離）；以清單與按鈕管控。  
- 本地模型（Qwen）做不到可靠算術與抄寫：匯率等數字改由 `fx` 腳本產出句子；晨報只能引用工具輸出。  
- 週偵察被模型帶偏過一次（自行亂查），已改成「只呼叫一次腳本」；仍要抽查。  
- GitHub 匿名 API 每小時 60 次；`ws-scout` 有 6 小時快取與過期回退。  
- 單一窗口：OpenClaw 結果由 openclaw-relay 轉送；OpenClaw 若不照規則寫 STATUS 行，10 分鐘後會以「格式不符」標記送出。`agent_work/openclaw/` 目錄 justin 不可寫，relay 狀態改放 `agent_work/watch/relay_state.json`。  
- 本機 Qwen 做週偵察需靠 cron `--script` 預先注入資料；Hermes cron 的工具型 terminal 呼叫會被 lifecycle guard 掃描預算擋下。  
- ws-watch 首次判定新錯誤的基線是「當下已存在的 H3 ERROR」，之後才算新增；目前 4 個既有 ERROR episode（EP7–10）屬基線。  
- IPv6 前綴更新只做了模擬驗證，未實際改 nft。  
- 休眠喚醒的 GPU 監控、3D 長衣物不穩、h3 兩個 commit 待 push 等為更早的待辦。

## 6\. 還原方式總表

| 項目 | 還原 |
| :---- | :---- |
| M13-6 root 部分 | `sudo bash m13/m13_6/root_m13_6.sh undo`（hooks、swap helper、netguard timer；chattr timer 另用 `root_m13_4c.sh undo`） |
| ws-watch | `systemctl --user disable --now ws-watch.timer` |
| Hermes 設定／SOUL／plugin | `~/.hermes.m13_6_20261202_102554/`（改動前備份）；plugin 前後差異見 m13\_6/evidence/\*.before |
| M13-5 沙盒 | `sudo bash m13/m13_5/root_m13_5.sh undo`；改動前備份 `~/.hermes.m13_5_20261201_213541/` |
| 舊 OpenClaw | 封存檔（不建議還原） |
| 舊 Hermes 排程 | `agent_work/archive/old_cron_<ts>.json`（22 個，含已移除的 6 個） |
| keepalive timer | `agent_work/archive/llama-server-keepalive.timer.<ts>` |
| h3 兩個修補 | 依 `h3-apply-patch` 反序還原（m13\_4c\_public → m13\_4c） |
| LoRA／RVC 鎖 | `root_m13_4b.sh undo chattr`、`root_m13_4c.sh undo` |
| 3D 預設 | `bash /mnt/c/ai_tools/media/asset3d/restore_defaults.sh` |

## 7\. H3 對接點總結

**已 verified：**

- 唯讀對接：`h3_status`、`/h3`、`ws-watch`（用唯讀端點偵測 H3 ERROR episode／clip）、晨報、`h3-studio` skill；Agent 對 H3 程式與資料庫唯讀（M13-4 定案）。  
- H3 通知改走 Hermes bot；H3 兩個核准修補（repo 未 commit）。  
- OpenClaw 與 H3 完全隔離（看不到檔案、連不到 API），不受信任的程式碼不能污染 canonical 資料。  
- 虛擬桌面可開 H3 Studio 截圖（唯讀觀察）。  
- 長任務走 `agent-job`（ltx-preview、asset3d、motion3d、img-gen）。

**planned（M14 之後）：**

- ai-inbox、統一多模態 RAG、gpu-lease-scheduler（M14）；自造工具工廠（M15）；Elio 語音（4-C）；三卡（4-E）；Graphiti。  
- H3 深度升級（DR-1～DR-6）：把 Hermes／OpenClaw 接進逐段生成與長片串接流程。  
- 把 `openclaw_task` 產出的第三方素材／工具，經人工檢查後再進入 H3 流程的正式交接協定。  
- H3 episode af7a4820 資料問題、DR-5 重試（既有待辦）。

## 6\. 最終版本與機制（M13-6e，2026-12-02）

| 元件 | 版本 | 備註 |
| :---- | :---- | :---- |
| Hermes | v0.23.6 | `hermes-safe-update`：網路步驟 3 次重試（退避 20／45 秒、逾時 300 秒），重試用盡才算失敗並回復；`--simulate-network-timeout` 可演練 |
| OpenClaw | 2026.12.1 | state DB schema 41；`openclaw-safe-update`：快照含 state 目錄與 openclaw.json，回復連同 state 一起還原；`--rehearse` 演練 2026-12-02 通過 |
| ComfyUI | v0.47.1 | 官方 `nodes_minimax_h3.py`；`comfy-rollback`（回 v0.46.2，`--dry-run` 已驗） |
| llama.cpp | b9235（上游 b12926） | 留到 M16 另建新版 build |

回復機制狀態：Hermes（自動回復，M13-6d 實際觸發一次）、OpenClaw（切換失敗自動還原程式目錄＋state，M13-6e 演練通過）、ComfyUI（`comfy-rollback` 還原 git、venv、custom\_nodes、節點檔）。 H3 新標準：暖機連續 3 次渲染中位數 \<= 97.97 秒；冷啟動（重啟 ai-comfyui 後第 1 次）\<= 115 秒。v0.47.1 實測：冷 100.08 秒，暖 94.50／89.89／90.94 秒（中位數 90.94）。 舊 ComfyUI 0.33 已封存移除，但 `/mnt/c/ai_tools/comfyui/{output,input,temp,user}` 仍是正式版與 H3 使用的目錄（`--output-directory` 等參數與 H3 的 workflow 模板根目錄指向這裡），不可刪。

## 更正（2026-12-02，H3-0 期間發現）

- M13-6e 刪除舊版 ComfyUI 0.33 目錄時，漏掉 H3 相容性檢查依賴 `/mnt/c/ai_tools/comfyui/comfy_extras/nodes_minimax_h3.py`（路徑由 `comfyui_output_root.parent` 推算，grep 不到字面路徑）。刪除後約 21:13～21:54 H3 渲染都會被擋（`H3_COMFYUI_INCOMPATIBLE:MISSING_FILE`）。  
- 已從封存 `/mnt/backup6tb/archive_m13_6e_comfy_legacy_20261202_211320.tar.zst` 只還原該檔（SHA256 `6c38809a…05e2b7`，與期望相符），H3 恢復渲染。此檔不可再刪。  
- 正解：以經審核的 H3 patch 讓檢查指向 comfyui-next 並更新期望雜湊，之後才能清掉舊目錄。