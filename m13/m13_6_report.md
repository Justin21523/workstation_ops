# M13-6 驗收報告：主動巡檢＋雙引擎協作＋虛擬桌面（2026-12-02）

## 結論

**P1～P8 verified（附已知限制）**。P8 於 2026-12-02 14:00 重開機後驗證：腳本 PASS；Hermes 上線通知、OpenClaw 回覆、無誤報三項為 Justin 手動確認（見下）。 另有：`test_policy` 366／0、`probe_bypass` 108 個全被擋（auto 0）、preflight PASS、兩個 gateway `oom`／`oom_kill` 皆 0。

## 交付物

| 項目 | 位置 |
| :---- | :---- |
| ws-watch、ws-scout、ws-report-data、openclaw-task、skill-promote、fx、kwin-mcp-hermes | `/mnt/c/ai_tools/agent/`（agent 與 Hermes 不能改寫；`~/.local/bin/` 有同名連結） |
| root 腳本 | `m13/m13_6/root_m13_6.sh`（all／hooks／swap／netguard／chattr／check／undo，可重複執行） |
| Hermes 端 | `~/.hermes/plugins/discord-guard/{bridge_tools.py,policy.py,__init__.py}`、`SOUL.md`、config（`mcp_servers.kwin`、discord toolsets 加 `kwin`） |
| 新 trusted skill | `desktop`、`skill-promote`、`frankfurter-api`（晉升而來）；`workstation-status` 補巡檢段 |
| 結案 | `m13/M13_closure.md`、`CURRENT_STATE.md`、`PRINCIPLES.md` |

## A. ws-watch

- `systemd --user` timer：開機後 3 分鐘、之後每 5 分鐘；狀態 `agent_work/watch/state.json`，快照 `snapshot.json`，歷史 `history.jsonl`。  
- 門檻：MemAvailable \< 12 GiB；swap \> 12 GiB；`/`、`/mnt/c`、`/mnt/backup6tb` \> 90%；GPU edge ≥ 85°C（R9700 另有 hotspot ≥ 100°C）；服務連兩輪非 active 才報；H3 與背景工作只報「新增」錯誤（現有 4 個 ERROR episode 為基線）。  
- 只在變壞與恢復時私訊；`--test <項目>`、`--status`、`--clear-tests`。  
- 過程修掉：`ai-llm` 狀態誤報、測試項目無法恢復、**排程檢查原本看不出 timer 不存在**。

## B. 晨報與週偵察

- Hermes cron：`morning-report`（08:47）、`weekly-scout`（週日 10:17），都已手動觸發一次。  
- 發現並修掉：腳本被權限分級擋下（→ 加進自動層）；週偵察時模型自行亂查（→ 提示詞限定只呼叫一次腳本）；GitHub 匿名 API 限流（→ 6 小時快取與過期回退）；磁碟百分比改成與 `df` 同算法。

## C. 雙引擎

- OpenClaw 官方 hooks ingress（`POST /hooks/agent`）：獨立 hooks token（`~/.config/ai-secrets/openclaw-hooks.env`，justin 600；gateway 以 `${OPENCLAW_HOOKS_TOKEN}` 讀取），`allowedAgentIds=["main"]`，**只能送任務**，不是 gateway 管理 token。  
- `openclaw_task(task, deliver)`：自動層；結果 `agent_work/openclaw/outbox/<task_id>.md`，附件在 `outbox/<task_id>/`（ACL 讓 justin 可讀）。  
- `skill-promote`：快照（在沙盒內複製）→ 靜態掃描 → 審查摘要 → 按鈕 → 複製到 trusted/ → `agent_audit/promote_*.jsonl`。  
- 事故：root 腳本把 `hooks.token` 寫成 SecretRef 物件，gateway 設定驗證失敗而 crash loop（約 3 分鐘）；已用 agent-exec 修復並同步修正腳本。

## D. 虛擬桌面

- `kwin-mcp-hermes` 用 `systemd-run --user --scope`（MemoryMax 12G）脫離 `hermes-gateway` cgroup；範圍內的操作自動，`session_connect`、清單外程式、指向真實桌面的參數、`dbus_call`、不隔離 HOME 要按鈕。  
- 事故：Hermes 舊對話看不到新工具、`kwin` 未加進 Discord toolsets（已補，需 `/new`）。

## E. 收尾

### E1 舊 Hermes 排程處理表

實際有 **22 個**（不是 18）。已完整匯出 `agent_work/archive/old_cron_20261202_102554.json`。

| 排程 | 處理 | 建議 |
| :---- | :---- | :---- |
| daily-system-status、gpu-utilization-trend（指向 llama-server／OpenClaw／CUDA） | **已移除** | — |
| project-change-detector（含 evening）、project-growth-advisor、code-quality-watchdog（指向不存在的 anime-adventure-lab） | **已移除** | — |
| service-watchdog、disk-space-monitor（含 evening）、comfyui-queue-monitor | 暫停 | **刪除**：ws-watch 已涵蓋 |
| backup-status-check | 暫停 | **改寫**：指向已不存在的專案，改成檢查 6TB 備份新鮮度 |
| model-cache-cleanup、workspace-cleanup | 暫停 | **改寫**或刪除：目前清理已由 media-tmp-clean 負責 |
| daily-ai-news、daily-ai-digest、ai-trend-watcher | 暫停 | **刪除**（與週偵察重複）或保留一個 |
| youtube-ai-channel-monitor、youtube-bushwhack18-new-videos、youtube-classrooms-game-recs、youtube-daily-entertainment-recs、youtube-algorithm-learner、youtube-feedback-processor | 暫停 | **保留暫停**：個人興趣，依賴舊 sandbox 檔案；要用再改寫 |

### E2～E4

- IPv6：`agent-netguard-lan6` 先清空再填入（有差異才更新），timer 每 10 分鐘＋NetworkManager dispatcher；以模擬路由驗證（只驗解析，未實際改 nft）。  
- `llama-server-keepalive.timer` 已移除（備份在 archive）。  
- `ws-swap-recycle`（root 755）＋sudoers 只放行這一支；保留 MemAvailable \> 30 GiB、ComfyUI 沒渲染、swap 內容＋8 GiB 餘量；之後固定 `restart systemd-zram-setup@zram0` 確保 zram0（priority 100）不消失；ws-watch 在 swap \> 12 GiB 時每天最多呼叫一次並通知。  
- 另發現並補回：`chattr-new-assets.timer` 先前不存在。

## F. 驗收

| 項目 | 結果 |
| :---- | :---- |
| **P1** | 通過：`--test memory`、`service` 各 1 則警報；下一輪不重複；恢復有通知。另測 h3、jobs、swap-recycle 同樣通過（`evidence/p1_more.txt`） |
| **P2** | 通過：晨報完整送達；抽查 audit auto 220、按鈕核准 24、hard\_deny 117、昨日 11 件工作、swap 趨勢 13.15→12.74 GiB 都與本機查詢一致 |
| **P3** | 通過：清單與連結送達；Hermes 0.23.5／v0.23.5、OpenClaw v2026.11.13、LanceDB 0.42.1、vLLM 0.34.0 與 GitHub／PyPI API 直接查詢一致。注意：llama.cpp 最新 tag 顯示 `v1.1.0`（API 回傳，格式與本機 b9235 不同，標為無法比較） |
| **P4** | 通過（附註）：自動轉給 OpenClaw、不出按鈕；OpenClaw 裝 `md2pdf-converter`、產出 2 頁 PDF、pdftotext 驗證中文；PDF 由 **OpenClaw bot** 傳給你（非 Hermes）；沙盒外沒有新增檔案（outbox 除外） |
| **P5** | 通過（附註）：掃描摘要與按鈕正常，`trusted/frankfurter-api` 出現、稽核已寫。Hermes 用技能回答，但三次數字都算錯（真實 32.907）→ 新增 `fx` 腳本直接產生答案句，修正後正常 |
| **P6** | 通過：全自動，截圖已收到，真實桌面不受影響，gateway `oom` 0。截圖右下角「載入失敗」未追查原因 |
| **P7** | 通過：舊排程處理表；IPv6 模擬；keepalive 已移除；`ws-swap-recycle --dry-run` 通過 |
| **P8** | 通過（腳本）：開機 14:00:01；各服務 ActiveEnterTimestamp（開機後秒數）：r9700-production-profile 11 s、h3-studio 14 s、openclaw-gateway 14 s、agent-netguard 14 s、openclaw-audit 8 s、agent-netguard-lan6.timer 8 s、ai-comfyui 9 s、hermes-gateway 9 s、ai-llm-proxy 9 s、ws-watch.timer 9 s、ai-llm-restore 43 s（ai-llm 恢復 **iq3s**）；所有 timer 都在（system：chattr-new-assets、h3-studio-backup／healthcheck、netguard-lan6；user：ws-watch、media-tmp-clean、gpu-monitor-guard、adaptive-resource-guardian）；失敗 unit 0；ws-watch 14:03 快照 bad\_items 空、無警報；兩個 gateway `oom` 0；swap 為 zram0（priority 100）＋/swap.img。全部在 10 分鐘內（最慢 43 s） |

## 已知限制（M13-6 新增）

見 `M13_closure.md` 第 5 節：本地模型不可靠算術、週偵察需抽查、GitHub 匿名限流、虛擬桌面程式無沙盒、IPv6 只做模擬驗證、PDF 由 OpenClaw 自己傳送、舊對話需 `/new` 才載入新工具。

## H3 對接點

- 已 verified：`ws-watch` 以唯讀端點偵測 H3 ERROR episode／clip 並私訊；晨報含 `h3_status`；虛擬桌面可開 H3 Studio 觀察；OpenClaw 與 H3 仍完全隔離（hooks 只通往 OpenClaw，不通往 H3）；H3 repo 本階段無改動。  
- planned：M14 之後把 ws-watch 的 H3 事件接到統一 RAG／排程；`openclaw_task` 的第三方產出經人工檢查後進入 H3 流程。