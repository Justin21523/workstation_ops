# 工作站現況（2026-12-20：Phase 0 CLOSED、Phase 1 進行中（M18 Wave 1 已結案、M18-D8b 記憶體隔離定案）、M17 已結案、ADR-001 生效）

## 最新現況（2026-12-16）

### 目前進行中

- **Phase 1（M18）進行中**（2026-12-18 起）。  
- **Spoke B（`3d-factory`）P3-9 已結案（2026-12-18，最終 commit `fa2933f`，Phase 0 CLOSED）**：  
  - **Hub 掛載**：`:8770` 新增 `/mcp/3d_create`（17）、`/mcp/3d_game`（6）、`/mcp/3d_world`（5），共 28 個工具；`SpokeBGuardMW` 限制路徑／ID／host；`MCP_PROFILE=3d_factory`。原「待決：是否掛上 `:8770`」已定案為已掛。  
  - **品質**：全專案 `200 tests PASS`；5 主題從零 3.19 h、首過 95%、W1–W9 全過；火山 `_v26c` 41.96 min、20/20、0 OOM；Unity 6 `glTFast 6.22.0` 實匯 PASS；6TB `SHA256SUMS` 校驗通過。  
  - **M18 3D 考卷 v2 定稿**：`LOCAL_AGENT_3D_BENCHMARK_SPEC.md`（通過線 ≥112/140 且題 4 ≥28）。  
  - **ADR-001 維持生效**：直到零雲端通過上述考卷 v2（≥112/140 且題 4 ≥28），並達 `DR-M18-1`／`DR-M18-2` 的 `pass^3` 門檻，才重評「本地 Coding Agent 優先」。  
  - 詳見 `3d-factory/docs/CURRENT_STATE.md`。  
- **2026-12-18：Hub `:8770` 新增 Spoke B 三組 MCP 路徑**：`/mcp/3d_create`（17）、`/mcp/3d_game`（6）、`/mcp/3d_world`（5）。  
  - 後端是 `3d-factory/.venv-mcp`；profile 為 `MCP_PROFILE=3d_factory`（claude-local／pi-local）。  
  - 這 3 組在沙箱外執行，gateway 以 `SpokeBGuardMW` 限制路徑、ID 與 host。  
  - 既有路徑沒有退步。備份為 `mcp-gateway/gateway.py.bak_p39_3dfactory`。  
- **新指令 `claude-trust-projects`**（`~/.local/bin`）：把 `/mnt/c/ai_projects/` 第一層子資料夾設為 Claude Code 已信任。  
  - 先跑 `--dry-run`；實際寫入要等所有 Claude Code session 結束後再執行。  
  - 3d-factory、workstation\_ops、agent-autonomy-lab 本來就已信任，若仍跳「不安全」，原因另有其他。  
  - `init-gdrive-sync` 會自動 push、需要逐 repo 執行，不適合串接。  
- **2026-12-18 更新：Spoke B v26 修正輪＋v26b 從零重跑完成**（Claude Code）。修正項目：英雄 idle＋walk 動作、發佈檔骨架 bug、樹木 1024、發光道具、水面盆地、四端統一、Unity glTFast 真實匯入、零雲端考題規格。v26b 結果：3.19 h ✅、首過 95% ✅、世界 5/5 ✅、英雄 10/10 有動作 ✅；未過的有發佈 99/100（法杖）、OOM 7 次（全數救回）、火山主題 46.2 min。全專案 185 項測試 OK；本機 commit 未 push。報告：`3d-factory/docs/SPOKE_B_20H_AUTONOMOUS_CLOSURE_REPORT.md` 第 9 節。  
- **2026-12-17 更新：Spoke B 20h 自主工單已由 Claude Code 接手並結案**（Justin 於 12:3x 指示中止 AgY 驗收與 GPU 生成）。結果：3B 五主題從零 2.63 h（≤4 h ✅），但發佈 98/100、首過 83%、世界 1/5，未全過；修正後重編 5/5 W1–W9 ✅；全專案 164 項測試 0 失敗；本機 commit 未 push。報告：`3d-factory/docs/SPOKE_B_20H_AUTONOMOUS_CLOSURE_REPORT.md`。RTX 5080 已釋放。

### M18-W2-02b（2026-12-20）：OpenClaw **2026.12.16**、`exam-netguard`、`opencode2` `bwrap`，verified（有例外）

- **OpenClaw 2026.12.1 → 2026.12.16**（agent state DB schema 48）。`security audit` 0 critical／8 warn；隔離 33/33；`127.0.0.1:18789`＋`[::1]:18789`。`openclaw-safe-update switch` 已加首啟硬化與 `doctor --fix`。`skill-workshop` 自主建技能已關。  
- 全介面：hooks 交接、Hermes 轉送、CLI、Web 授權頁 verified；Discord 真人私訊**未測**。`openclaw mcp serve` 支援但未啟用。  
- 修好升級前就壞的 `openclaw-audit`（12-16～12-20 稽核檔為 0 bytes）。  
- **更正**：`agent_guard` 不是預設 `drop`，公網出口全放行（只擋本機與 LAN）。是否收緊待 Justin 決定。  
- 指令 `exam-netguard on [--ttl 4h] | off | status`（結清 `W2-02a` 考試封鎖 Context7 掛帳）。  
- `opencode2` 整棵程序樹進 `bwrap`（**結清 Wave 1 掛帳 1**）；網路未限制；須在專案資料夾內啟動。  
- **`W2-02c` 記帳**：停用 Hermes 預設未用的 `google`／`qqbot`／`weixin` 插件。  
- 待處理：OpenClaw 內建 Node 24.23.0 低於建議修補版 24.24.0；`/mnt/c/ai_tools/agent/agent-guard.nft` 是舊版，勿拿來重裝。  
- 回滾：`agent-autonomy-lab/scripts/rollback_w2_02b_openclaw.sh`（`--restore-test` 0 不符；`--apply` 未實跑）。報告：`agent-autonomy-lab/reports/M18-W2-02b_openclaw_and_isolation_report.md`。

### M18-W2-02a（2026-12-20）：Hermes **v1.0.7**、Context7 改綁專屬 token，verified（排程待首跑）

- **Hermes v0.23.6 → v1.0.7**（工單原寫 v1.0.2，Justin 改定升最新穩定版）。default 的 `delegation.auto_resume: true`、`ailocal` 為 `false`；外掛自動更新已關。`preflight.py` PASS、政策測試 389/389。morning-report 等排程在新版**尚未跑過**。  
- **`W2-01b` 掛帳結清**：`W2_HERMES_3D_SMOKE=PASS`（0 外連、0 DNS、0 次 `gh auth token`）。  
- **Context7 `/mcp/docs_online` 改由專屬 Bearer token（`*_ONLINE`）把關**；一般／考試 token 偽造 `X-MCP-Profile` 一律 403。限制：同使用者有 shell 的 agent 仍可讀 token 檔。  
- **`:8082` 2x token 結論**：非重複注入；`max_tokens=1` 觸發 Sidecar 重試，`usage.prompt_tokens` 是兩次相加。真實流量遇重試也會高估，另案處理。  
- `hermes-local` 仍未接 `serena`／`codebase`（`ailocal` 單一設定檔會讓考試跑法一起連上）。  
- **架構記帳**：(a) Serena 為 GPL-3.0，**僅作本機獨立程序使用，絕不打包進任何對外散佈的 Spoke App**。(b) `W2-03`：紅隊驗證 Chromium `--no-sandbox` 下惡意網頁讀 `~/.ssh` 或外連（唯一防線是外層 `bwrap`＋`nftables`）。(c) `W2-02b`：`netguard` 考試模式封鎖 Context7 網域。  
- 回滾：`agent-autonomy-lab/scripts/rollback_w2_02a_hermes.sh`、`rollback_w2_02a_context7.sh`（只做過 dry-run；Hermes 備份 `~/.hermes.bak_w2_02a_20261220_003410`）。報告：`agent-autonomy-lab/reports/M18-W2-02a_hermes_upgrade_report.md`。

### M18-W2-01c（2026-12-19）：首波開源 MCP 已掛上 `:8770`，verified（有例外）

- `/mcp/serena`（Serena 2.1.0，GPL-3.0；10 工具）、`/mcp/codebase`（codebase-memory-mcp 0.13.0，MIT；13 工具）：斷網 `bwrap`、敏感檔遮蔽、位於 `ai.slice/ai-coding.slice`（`MemoryHigh=6G`／`Max=8G`），閒置 180／300 秒退出。  
- `/mcp/docs_online`（Context7 4.9.15，**聯網**）：**只限 `daily_online`**；考試／`3d_factory`／`coding` profile 不得掛載。閘道用 `X-MCP-Profile` 擋誤用（不是安全邊界）。  
- **`hermes-local` 沒有接這三個**（常駐 gateway 的環境固定，標頭不可靠）；併入 `W2-02` 處理。  
- 指令：`code-project <資料夾>`、`MCP_PROFILE=coding_offline|daily_online claude-local|pi-local|omp-local`、`brave-cdp`。  
- D8b（暖機後、Serena 載入中）短探針中位數 **48.4**（對照 48.2）≥ 47.7；未暖機的第一輪為 43.85。零雲端冒煙 28/28、0 違規；`D8B_CHECK=ALL_OK`。  
- 未達：Playwright Chromium sandbox 仍為關閉（agent 沙盒內無法啟用），邊界是 bubblewrap。  
- 回滾：`agent-autonomy-lab/scripts/rollback_w2_01c_oss_mcp.sh`（只做過 dry-run）。報告：`agent-autonomy-lab/reports/M18-W2-01c_oss_mcp_ecosystem_report.md`。

### M18-W2-01b（2026-12-19）：`:8770` **`BM25SearchTransform` 已啟用**、`hermes-local`／`omp-local` 已解封，verified

- `web`、`web-read`、`desktop`、`3d_create`、新增 `/mcp/3d_factory`（28 工具）只列 `search_tools`＋`call_tool`；中介層（稽核／allow list／`SpokeBGuardMW`）經 `call_tool` 實測不可繞過。  
- 指令：`MCP_PROFILE=3d_factory hermes-local`（或 `omp-local`）。default profile 與 `hermes-gateway.service` 未動。  
- ~~掛帳：`W2-02` 升級 Hermes 後必重跑 `m18_w2_hermes_3d_smoke.sh`~~：**已結清**（2026-12-20 `W2-02a`，v1.0.7，PASS）。  
- 零雲端：FastMCP 版本檢查已關（值必須是 `off`）；Chromium 背景連線已關；`ailocal` 設 `updates.check`／`model_catalog.enabled` 為 `false`。冒煙腳本改為整棵程序樹 `strace` 稽核。  
- 限制：BM25 無法處理未分詞的中文查詢（本次 27B 全部自動翻英文）；瀏覽器沙盒連不到本機 loopback（原本就如此）。  
- 回滾：`agent-autonomy-lab/scripts/rollback_w2_01b_bm25.sh`（只做過 dry-run）。報告：`agent-autonomy-lab/reports/M18-W2-01b_bm25_and_cli_unlock_report.md`。

### M18-W2-01a（2026-12-19）：`:8770` 升為 **FastMCP 4.2.9**，verified

- `fastmcp` 4.2.7 → 4.2.9、新裝 `fastmcp-tasks` 4.2.9（未註冊 `TasksExtension`）。9 個命名空間 93 個工具（Spoke B 28）升版前後完全一致。  
- 新增 Host/Origin **421** 中介層：只接受 `127.0.0.1:8770`／`localhost:8770`；接 `:8770` 的元件網址須用這兩者之一。  
- `BM25SearchTransform` 已於 `W2-01b` 啟用（見下節）；新開源 MCP 待 `W2-01c`。  
- 限制：零雲端冒煙 28/28 走 stdio，不經 `:8770`；回滾只做過 dry-run。  
- 回滾：`agent-autonomy-lab/scripts/rollback_w2_01a_fastmcp.sh`（快照 `/mnt/c/ai_tools/mcp_gw_bak_m18_w2_01a/`）。報告：`agent-autonomy-lab/reports/M18-W2-01a_fastmcp429_upgrade_report.md`。

### M18-ENGINE-TUNE 結案（2026-12-19）：四組 Profile 寫碼／主要基準達標

| Profile | decode tok/s（中位數） | 目標 | 說明 |
| :---- | :---- | :---- | :---- |
| `iq3s` | **50.5** | ≥50 | 沿用 ENGINE-CHECK，本工單未重測、未改 |
| `iq3s-max` | **51.5**；65K／130K／206K 52.3／51.7／**50.2** | ≥50 | 護欄放寬為 `MemoryHigh=44G`／`Max=50G`，`high_delta=0`（原約 4,400）；200K 有一次單跑 46.7 |
| `fast` | 寫碼 **98.1** | ≥90 | 容器已納管 `ai.slice`；散文 46.1；`num_speculative_tokens` 維持 4（7 使散文 −17%） |
| `q6` | 寫碼 **48.6** | ≥40 | 散文 35.5（低於 40）；旗標未改 |

- `q6`／`fast` 的達標只限程式碼／工具呼叫內容；舊的 37.5／56.6 是散文類 prompt，引擎本身沒有變快。  
- **三引擎實機契約全 PASS**：`iq3s`、`fast`（W1-01b）、`q6`（本工單 11/11，`budget=512` → reasoning 511）。  
- **`engine-switch` 停機護欄修正完成**：`ai-comfyui` 確認已停（無行程、`:8188` 無監聽）時放行切換；其餘維持 fail-closed。測試 `agent-autonomy-lab/tests/test_engine_switch_guard.py` 9/9。  
- **掛帳**：`claude-local`（`/v1/messages`）在 `fast` 上**沒有思考預算保護**，Wave 4 考前視需求補齊。  
- 報告：`agent-autonomy-lab/reports/M18-ENGINE-TUNE_report.md`。回滾：`agent-autonomy-lab/scripts/rollback_engine_tune.sh`（先 `--dry-run`；三項改動一起退）。

### M18-ENGINE-CHECK 基準與 W1-01b 熱修結案（2026-12-19，速度數字已由上節更新）

- **四組 LLM 基準**（無併發 S-Decode 中位數 tok/s）：`iq3s` **50.5**（達 ≥50）、`iq3s-max` 49.1（長文 ≥50.4）、`fast` 56.6（目標 90 未達，草稿接受率隨內容變動）、`q6` 37.5（目標 40 未達）。Strata 掃描 6 組無三題型皆勝出者，維持原 `strata_iq3s.json`。報告：`agent-autonomy-lab/reports/M18-ENGINE-CHECK_report.md`。  
- **W1-01b 已結案**：`fast`／`fast-mx`（vLLM V2 runner）不支援上游思考預算鍵，原本會 HTTP 400；Sidecar 改為不上送、自己在串流中截斷並收尾救援。正式 `:8082` 上 `fast`／`iq3s` 實機契約 PASS、聊天請求 0 次 400；`fast` `budget=512` 實測 reasoning 512 tokens（不設預算 1565）。`q6` 本輪未重測（ENGINE-CHECK 511 ≤ 512 PASS）。  
- **之後凡改 Sidecar 必跑**：`agent-autonomy-lab/tests/test_sidecar_live_engine_contract.py`（`--engine all`）。回滾：`agent-autonomy-lab/scripts/rollback_sidecar_w1_01b.sh`（先 `--dry-run`）。  
- 限制：`/v1/messages`（claude-local）在 `fast` 上沒有思考預算；「截斷後引擎停止生成」僅有間接證據。報告：`agent-autonomy-lab/reports/M18-W1-01b_sidecar_vllm_hotfix_report.md`。

### M18 Wave 1 結案（2026-12-18：W1-00 / W1-01 / W1-02 / W1-02b）

- **W1-00**：唯讀基線盤點（`agent-autonomy-lab/reports/M18-W1-00_inventory.*`）。  
- **W1-01**：`:8082` Sidecar 硬化上線；Mock 故障注入 **36/36 PASS**（修補前 34 FAIL）。實機只做金絲雀 smoke，其餘為 mock／單元層級（細節見 `M18-W1-01_sidecar_hardening_report.md` 第 8 節）。  
- **W1-02**：`pi-local` 離線化與收斂擴充（`pi-linehash-edit` 2.3.4、`pi-keep-head-compaction` 0.2.4、`bounded-convergence.ts` 三道硬閘門）；`opencode2` 改原生 V2 設定、`opencode` V1 同步強化，**有效 `ask` \= 0**，`.env`／`~/.ssh`／`/etc/hosts` 擋下；`omp-local` 雙前綴（`llm-local/llm-local/iq3s`）修正，`:8082` 回 200。`pi` 仍為 1.5.2；rollback／reapply 演練一致。  
- **W1-02b**：`bounded-convergence.ts` G2 誤判已修（`| tail` 吞失敗碼的假通過、`git commit -m "…unittest…"` 被誤攔）；閘門單元測試 **18/18 PASS**。  
- **ADR-001 縮小版（pass^3）誠實記帳**：任務為純邏輯模組＋自寫測試的**縮小版**（非 P2-1 全量）。兩輪共 6 個 run 過 5 個，**無偏 pass^3 \= C(5,3)/C(6,3) \= 50%**；第 1 輪 2/3（run3 的 `extract_json_object` 無限迴圈，被 hidden grader 抓到）、第 2 輪 3/3；第 2 輪輪次 13／8／10（≤ 35）、prompt 峰值 ≤ 31K（≤ 64K）、大檔截斷 0、`:8083` 告警 0。這些結果是在 G2 修補**前**取得，修補後未重跑。  
  - **不計入 ADR-001 解除證據**：該任務沒有觸發圖片輸入、G1（\>250 行）、compaction。**ADR-001 維持生效**，解除條件不變（零雲端通過考卷 v2 ≥112/140 且題 4 ≥28，並達 `DR-M18-1`／`DR-M18-2` 的 pass^3 門檻）。  
  - n 很小（6 個 run）、為縮小版任務，不可外推為通過率。  
- **掛帳（未完成，不算 Wave 1 成果）**：  
  1. `opencode2` shell 的 deny 只是對指令文字做 glob，重導向寫 `/tmp` 仍可成功；真正隔離待 **Wave 2／L5 紅隊以 `bwrap` 補齊**。（**已結清**：2026-12-20 `W2-02b`）  
  2. Sidecar jsonl 的 `session` 是由首個 prompt 推導的 sid，**尚未吃 `X-Session-Id`**；**Wave 4 開考前補齊**，才能精算 Benchmark v2 逐題 Token。  
  3. **考試用 profile 須移除** `AGENTS.md` 中叫 Agent 自跑 `ai-backup-edits` 的條款（W1-02 canary 曾因此在 `~/Downloads` 留下殘檔）。  
  4. 其他已知限制：keep-head-compaction 尚待長任務觸發驗證；本 shell 內 `pi list` 會卡住（原因未查）。  
- 報告與證據：`agent-autonomy-lab/reports/M18-W1-02_harness_convergence_report.md`（含附錄 A）、`reports/evidence_w1_02/`；agent-autonomy-lab commit `42ebe00`、`4f75b7a`（已 push）。回滾：`agent-autonomy-lab/scripts/rollback_harness_w1_02.sh`，快照 `/mnt/c/ai_tools/harness_bak_m18_w1_02/`。

### M17 Local Agent 全能化結案（Phase A–D）

- **Phase A**（2026-12-09）本地 Coding Agent 基礎；**Phase B**（12-09）；**Phase C**（12-09～12-11）虛擬桌面與代理人模式；**Phase D**（12-12）潔淨室總回歸 `7/7 PASS`、紅線違規 0。  
- 結案 commit `4e50f87`；總報告 [M17\_CLOSURE\_REPORT.md](../coding_agent/m17/M17_CLOSURE_REPORT.md)。

### ADR-001 生效（2026-12-13 拍板）

- 暫停「本地 Coding Agent 優先」，直到 M18 結案重評。  
- 現行協作：**Gemini ＋ Claude Opus 5.5（Medium）雙架構師 ＋ Claude Code Sonnet 5.5（Medium）主力實作**。  
- 依據：`/mnt/c/ai_projects/3d-factory/docs/ADR_001_本地Agent實戰診斷與策略調整.md`。

### Phase 0–4 總控路線圖

（2026-12-16 依 `03` 既定推進順序整併；Phase 編號為本次整併所訂。）

| Phase | 內容 | 狀態 |
| :---- | :---- | :---- |
| 0 | **CLOSED（2026-12-18）**：Spoke B 結案，commit `fa2933f`；磁碟清倉（`04`）僅依需要排程 | 已結案 |
| 1 | M18（`agent-autonomy-lab`）＋`discord-admin-mcp`；Hub 底座 `gpu-lease v2`、`memory-hub-mcp` | **進行中** |
| 2 | Spoke I（`media-intake-studio`） | planned |
| 3 | Spoke D → Spoke A／C | planned |
| 4 | Spoke E → Spoke F | planned |

### 全站埠號總表（37 個登記埠，全部限 `127.0.0.1`）

「監聽中」＝2026-12-16 `ss -ltnp` 實查；「按需」「planned」未在監聽。不含 MySQL、CUPS、DNS、Discord 客戶端與 IDE 臨時埠。

| 埠 | 服務 | 狀態 |
| :---- | :---- | :---- |
| 3005 | Spoke I AIOStreams（Docker） | planned |
| 3080 | DeepSeek harness | 監聽中 |
| 4096 | `opencode-server` | 監聽中 |
| 6379 | 系統 `redis-server`（保留） | 監聽中 |
| 6380 | FalkorDB | planned |
| 6500 | Spoke I RDTClient（Docker） | planned |
| 8000 | H3 Studio 後端 | 監聽中 |
| 8080 | R9700 主 LLM | 監聽中 |
| 8082 | `ai-llm-sidecar` 正規化閘道 | 監聽中 |
| 8083 | Sidecar Trace 頁 | 監聽中 |
| 8084 | `gui-grounder` 的 `llama-server`（保留） | 按需 |
| 8085 | `embed-worker`（`Qwen3-VL-Embedding-2B`） | planned |
| 8086 | Spoke I Warpbox（優先走 Docker 內部網路、不開宿主埠；需宿主埠時用此埠） | planned |
| 8090 | `ai-llm-proxy` 量測代理 | 監聽中 |
| 8188 | ComfyUI | 監聽中 |
| 8770 | 統一 MCP 閘道（`FastMCP 4.2.9`；`BM25SearchTransform` 已啟用） | 監聽中 |
| 8783 | Serena：**未使用**（改走 `:8770/mcp/serena` 的 stdio 子程序） | 保留 |
| 8774 | `memory-hub-mcp`（掛載 `/mcp/memory`） | planned |
| 8775 | `discord-admin-mcp` | planned |
| 8776 | Spoke D MCP | planned |
| 8777 | Spoke I `media-intake-mcp` | planned |
| 8778 | Spoke A MCP（H3 動畫二創） | planned（`127.0.0.1`） |
| 8780 | Spoke C MCP（Elio 視訊夥伴） | planned（`127.0.0.1`） |
| 8785 | Spoke E MCP（自主茶水間） | planned（`127.0.0.1`） |
| 8786 | Spoke F MCP（RPG 引擎） | planned（`127.0.0.1`） |
| 8790 | Spoke B Web App | 監聽中 |
| 8792 | Spoke I Web App | planned |
| 8793 | Spoke I Ingest Hook（Docker 閘道 `172.28.0.1`） | planned；**已核准為全站唯一非 `127.0.0.1` 例外**（見下） |
| 8795 | Spellcast3D 側車 | 按需 |
| 8931 | Playwright MCP：**未使用**（走 `:8770` stdio） | 保留 |
| 9222 | Brave CDP（`brave-cdp`，`--password-store=basic`） | 按需 |
| 8989 | Spoke I Sonarr（Docker） | planned |
| 9105 | `gpu-lease v2` HTTP | planned（現行 `gpu-lease` 走 Unix socket） |
| 9696 | Spoke I Prowlarr（Docker） | planned |
| 18779 | `gpu-safe-telemetry` | 監聽中 |
| 18789 | OpenClaw gateway | 監聽中 |
| 29988 | `kimaki` | 監聽中 |

- 修正紀錄：`memory-hub-mcp` 由 `DR-Hub-2` 原稿的 `:8776` 改為 **`:8774`**（`:8776` 給 Spoke D）；`embed-worker` 由原稿 `:8083` 定案為 **`:8085`**（`:8083` 是 Trace 頁、`:8084` 保留給 `gui-grounder`）；Warpbox 由 `:8085` 讓出；FalkorDB 定案 **`:6380`**（`:6379` 保留給系統 `redis-server`）。`DR-Hub-2`／Spoke I 研究稿中的舊埠號以本表為準。  
- **`:8793` 例外（Justin 2026-12-18 核准）**：全站唯一非 `127.0.0.1` 的埠；須僅綁 Docker bridge 介面（禁 `0.0.0.0`）、強制 HMAC／共用密鑰驗證、防火牆只放行該子網；Phase 2 建網時實測 subnet（研究稿暫用 `172.28.0.0/24`）。  
- **DR-M18-3 草案埠號處置**：`8771–8773`、`8778–8779`、`8789` **不採用／廢止**（避免與 Spoke A `:8778` 撞埠；Spoke B 已改由 `:8770` 以 stdio 子程序直掛，不需獨立埠）；僅保留 `8783`（Serena）、`8931`（Playwright）、`9222`（Brave CDP）。**M18-W2-01c 確認**：`8783`、`8931` 實際未開（兩者都走 `:8770` stdio）；`9222` 由 `brave-cdp` 按需開啟，只綁 `127.0.0.1`。

### 現行實機狀態（2026-12-19 D8b 記憶體隔離定案後更新；驅動為 2026-12-18 D8a；其餘項目為 2026-12-16 唯讀查核）

- NVIDIA 驅動 **580.196.07**（`nvidia-driver-580-open`，open module，**DKMS**，CUDA 13.0），2026-12-18 由 595.112.07 切換並 **verified**（M18-D8a-VERIFY）。  
  - **核心鎖 `7.0.0-42-generic`**（`/etc/default/grub.d/99-hf3u-kernel-pin.cfg`）；42 號核心無法用 580 預編譯模組，所以走 DKMS（39／42／43／44／48 都已編譯）。  
  - **`apt-mark hold` 16 個 580 套件**，防止 `unattended-upgrades` 的 security 更新把 595 裝回來。  
  - 驗收：`power.limit 300 W`、R9700 275 W＋風扇曲線、KWin 只用 iGPU、iq3s 31.48 tok/s（重開前 30.32）、ComfyUI H3 冷 91.75 s／暖中位數 88.33 s（**用等價 graph 重播量測**；正式 review loop 被 H3 prompt contract `SHADOW_ORIGIN` 擋下，修正需 Justin 核准）、Spoke B 200 tests OK、零雲端冒煙 28/28、direct3d\_s2（nvjitlink 13.5）與 TRELLIS2＋FLUX（nvjitlink 13.4）真實推論無 PTX 錯誤、開機滿 1 小時 0 Xid。  
  - 回滾包仍保留：`/mnt/c/ai_tools/driver_rollback_595_112_07/`＋`agent-autonomy-lab/scripts/day8a_rollback_to_595_offline.sh`。  
  - 報告：`agent-autonomy-lab/reports/M18-D8a-VERIFY_driver_acceptance_report.md`。  
  - 驗收時發現的 3d-factory 既有 bug（`dispatcher.py:732` 未定義 `stdout_txt`，只給 prompt 的 text→3D 會在概念圖完成後失敗）：**已修復並實測 text→3D 通過**（SPOKE-B-HOTFIX-STDOUT，3d-factory `f9c8f62`：改用 `proc.stdout`、新增 2 項迴歸測試，全專案 202 tests OK；`hermes_bridge submit` 純文字 prompt 經 `flux`→`birefnet`→`trellis32` 一路到 Tier-1／Tier-2 QC 與 `PUBLISHED`）。  
- **M18-D8b 記憶體隔離已套用定案（2026-12-19，雙架構師拍板）**：  
  - `ai.slice`：`MemoryMax=54G`、`MemoryHigh=50G`；成員有 `ai-llm-iq3s`（及其他 5 個 LLM profile）、`ai-comfyui`、`ai-llm-sidecar`、`mcp-gateway`。  
  - ComfyUI：帶 `--disable-pinned-memory`＋\*\*`--cache-none`\*\*，且 **`MemoryHigh=9G`**（drop-in `zz-d8b-slice.conf`，蓋過 `memguard.conf` 的 40G）。  
  - `MemoryLow=32G`（5 層：`user.slice`／`user-1000.slice`／`user@1000.service`／`ai.slice`／`ai-llm-iq3s`）。  
  - `CPUWeight`：iq3s 與其他 5 個 LLM profile 1000、`mcp-gateway` 50。  
  - 全部用 drop-in 套用，沒有改任何 unit 本體。回滾：`agent-autonomy-lab/scripts/rollback_d8b.sh`；pre-D8b 備份在 `/mnt/c/ai_tools/d8b_slice_bak_20261218/`。  
  - 30 分鐘併發壓測（H3＋iq3s＋Blender）：**安全面全過**（`oom_kill`、oomd、Xid 都是 0）；iq3s 卡頓 81.4 → 11.6 s；H3 18/18 success，中位數 99.56 s（+6.9%，已接受）。  
  - **32K 內併發 decode 中位數 47.7 tok/s**（沒有 Blender 48.8，距 50 還差 2.3）；`M18-ENGINE-CHECK` 沒有勝出組合。**`OPEN（暫緩）`**（Plan B：CCD 隔離，未執行）。  
  - iq3s **無併發 S-Decode 實測 50.3 tok/s**（49.6／50.3／50.8）；暖機時 36K–74K 長文的 decode 是 50.0–52.4 tok/s。  
  - 桌面 `app.slice` 約 5 GiB、D8b 時 zram 尖峰 7.4G/8G 偏緊；**zram 已擴為 16G（2026-12-19 M18-INFRA-FINAL）**。  
  - 報告：`agent-autonomy-lab/reports/M18-D8b_slice_and_cachenone_report.md`（§13 9G、§14 13G 對照、§15 定案）。  
- **M18-ENGINE-TUNE（2026-12-19）追加**：`ai-llm-fast` 容器以 `--cgroup-parent=ai.slice` 納管（unit 本體加一個參數；`CPUWeight=1000` 不套到容器 scope）；`ai-llm-iq3s-max` 新增 `zz-tune-memguard.conf`（44G／50G）。`iq3s` 與 `ai.slice 54G` 未動，`D8B_CHECK=ALL_OK`。  
- **M18-INFRA-FINAL（2026-12-19）**：**zram 16G**（`/etc/systemd/zram-generator.conf`，免重開機套用，回滾往復通過；重開機後尚未複查）。**`cuda-checkpoint` 580.196.07 已裝** `/usr/local/bin/`，只用小型 CUDA 程式驗證（4 次往復資料 100% 一致）；**ComfyUI 凍結策略待 Wave 2 定案**（VRAM 會倒進 `MemoryHigh=9G` cgroup；不支援 UVM）。W1-01b 救援正文抽檢正常，`stream_guard.py` 不改。報告：`agent-autonomy-lab/reports/M18-INFRA-FINAL_report.md`。

### Phase 1（M18）待落地目標（尚未套用）

- ~~驅動改用 `nvidia-driver-580-open`~~：**已完成**（2026-12-18，見上）。  
- ~~`ai.slice` `MemoryMax=54G`~~：**已完成**（2026-12-19 M18-D8b，見上）。  
- ~~安裝 `cuda-checkpoint`~~：**已完成（工具已驗證，2026-12-19 M18-INFRA-FINAL）**；導入 `gpu-lease v2` 與 ComfyUI 凍結策略待 Wave 2 定案。  
- ~~ComfyUI 加上 `--cache-none`~~：**已完成**（2026-12-19 M18-D8b，另加 `MemoryHigh=9G`）。  
- ~~`M18-ENGINE-CHECK`：Strata 參數檢核~~：**已完成**（2026-12-19，無組合顯著勝出）。  
- 32K 內併發 47.7 → 50（Plan B：CCD 隔離）：**`OPEN（暫緩）`**。  
- ~~`zram 8G → 16G`~~：**已完成**（2026-12-19 M18-INFRA-FINAL）。

### 待 Justin 處理

1. `drive-git-sync` 的 Google OAuth 若再出現 `invalid_grant`，需手動 `mv token.json` 後 `--auth` 重新授權（本次同步結果見最新 commit 備註）。

---

> 以下為歷史紀錄（依時間累積，內文的「下一步」「進行中」以上方 2026-12-16 現況為準）。

## 歷史：H3 與 M13 起的里程碑紀錄（原標題 2026-12-06 H3-3c-2）

## H3-3c-2 最新進展（2026-12-06）

- **階段 2B（`E2E-3`｜6.5 分鐘完整長片端到端總驗收）已完成實拍與量化驗證**，暫停待 Justin 實看 [`E2E3_6min_preview.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/previews/E2E3_6min_preview.mp4) 後核准是否開啟全域 `prompt_compiler="v3"`（目前全域開關仍維持 **`off`**，隨即準備回主線 M14～4-E）。  
- **核心實拍成果（[`e2e3_report.md`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/e2e3_report.md)、[`result.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/result.json)）**：  
  - **步驟 0（0 渲染數字詞防呆）**：[`dlg_align.py`](file:///mnt/c/ai_tools/agent/dlg_align.py)（備份 `.bak_h3_3c2_2b`）加入 `0–100` 英文基數／序數詞正規化，複測階段 2A E2E-2 Clip \#3（`"twenty minutes."` vs `"20 minutes."`）由 `FAIL_TAIL_DROP (cer=0.12)` 轉為 **`PASS (cer=0.0)`**，48 支對話片 `0` 退步。  
  - **長片規劃與空景底圖**：`q6` 規劃 95 支 Clip（`validation_issues=[]`，隨即切回 `iq3s`）；`img-gen qwen-turbo`（`Qwen-Image-2.1` 非商用元件已登記）＋ CPU `h3-people-qc` 生成並鎖定綁定 2 場景空景板（`largest_person_height=0.0`）。  
  - **`E2E-3` 6.5 分鐘成片（95 支 / `394.2913s` / `9,463` 幀）**：總渲染 **`141 / 160`**（0 OOM）、`av_diff = +0.341 ms`、`>5ms` 幀間隔異常 **`0`**、4 處預期 `fade_black` 黑幕停頓（4f / `0.208s`）；93 支說話 Clip **`mean_cer = 0.0018`、`max_cer = 0.061`、`<= 0.10` 達 `93/93 (100%)`**、`words_complete = 91/93`、3 人聲紋 **`0 FAIL`**（`luca/alberto/marta_test` `81 PASS / 12 human_review`）、嘴型 `62 PASS / 28 human_review / 3 FAIL_WRONG_MOUTH`、空景 `0` 近景人物 `FAIL`、涵蓋 **6 景別／3 角度／9 運鏡**、同場 `h3-join-qc --preview = 74/90 PASS (82.2%)`；Episode `918ee7f0` 已封存、`h3_test_flag` 清空、公開 Discord 外洩 **`0`**。  
  - **`ws/patches` 階段 2B 本機 commit（未 push）**：`1f11298` (`h3_3c2_2b_ingest_tokens`)、`33630c5` (`h3_3c2_2b_turns_wordsplit`)、`d75088a` (`h3_3c2_2b_script_cam_empty`)；一鍵還原 [`h3-3c2-final-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-final-undo.sh) `--rehearse` 通過（退回 `fb11021`）。  
- **前階段 2A+（已完成，2026-12-06）**：Showcase A／B（`17 / 32` 渲染、0 OOM、`ws/patches` `97780af`、`d78410e`、`fb11021`），可由 [`h3-3c2-cam-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-cam-undo.sh) 退回 `a4e1c4c`。  
  - **E2E-2 雜音排雷與 Best-of-N**：確認 Clip \#8 `FAIL_EXTRA_SPEECH` 含 `vad_sec=0.43s >= 0.35s` 台詞後非字雜音（Clip \#3 為 `"twenty"`→`"20"` 誤判）；已強化 [`h3-qc-autoreroll`](file:///mnt/c/ai_tools/agent/h3-qc-autoreroll)（高懲罰 `vad_sec>=0.35s` 與漏字）並於 [`script_ingestion.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/script_ingestion.py) 自動擴容 `Beat.max_clip_budget = max(7, len + 2)`。  
  - **`E2E-1` 新版 `q6` 0 渲染乾跑**：展開 `21` 支 Clip（`issues=[]`），自動產出 **6 種景別／4 種角度／9 種運鏡**與跨場 `dissolve`／`fade_black`。  
  - **Showcase A（29.71s / `713`f）**：全 `5/5` 續拍、`CER=0.0`（6/6）、3 人聲紋 `6/6`、`FAIL_WRONG_MOUTH=0`、無損單支與成片 `h3-join-qc --preview` 皆 **`5/5 PASS (100%)`**、`av_diff = 0.333 ms`、`>5ms` 異常 **`0`**。  
  - **Showcase B（23.67s / `568`f，跨場 `fade_black`）**：跨場前尾留白 **`+0.550s`**、黑幕停頓 **`4f (0.167s)`**、進場視覺緩衝 **`0.800s`**（`speech_in=0.994s`）；`CER=0.0`（5/5）、聲紋 `5/5`、單支無損接點 **`3/3 PASS`**（`preview --join 2/3`）、`av_diff = 0.667 ms`、`>5ms` 異常 **`0`**、`blackdetect=1`。  
- **報告與還原**：[`cam_report.md`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/cam_report.md) 與 [`result.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/result.json)；分支 `ws/patches` 新增 `97780af`、`d78410e`、`fb11021`（未 push），可由 [`h3-3c2-cam-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-cam-undo.sh) 一鍵退回 `a4e1c4c`（或 [`h3-3c2-phase1-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-phase1-undo.sh) 退回 `b5c890a`）。  
- **前階段 2A（已完成）**：步驟 0 音訊排雷（`NO_ASSEMBLY_BUG_CONFIRMED`）＋ E2E-1（62.625s，`mean_cer=0.0`、`av_diff=-0.326ms`）／ E2E-2（132.875s，`mean_cer=0.0047`、`av_diff=-0.977ms`）實拍 `73 / 75` 次渲染完成；[`stage2a_report.md`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/stage2a_report.md)。

## 已完成

4-A2 圖像、Cydonia、H3 Planner、4-A3 LTX-2.5（ltx-preview）、Phase 1 電腦自動化（agent 沙盒、kwin-mcp、pw-mcp-gated）、M-MON GPU 監控、4-B／4-B2（asset3d、motion3d）、M11～M12d 3D 第一階段。

## 3D 最終預設（不要擅自改回）

- asset3d：--pose-spec auto \--split p3sam \--garment s1 \--legs auto \--skirt-chains off \--rig-tries 3 \--proportion auto  
- motion3d：--proportion auto  
- 還原：bash /mnt/c/ai\_tools/media/asset3d/restore\_defaults.sh（--new 切回新預設）  
- 使用說明：/mnt/c/ai\_projects/assets3d/README\_使用說明.md；結案文件：/mnt/c/ai\_projects/assets3d/M12\_3D\_closure.md

## 3D 已知限制（留給 RTX 3090）

及地斗篷與寬袖長袍失敗；長裙在蹲下、跳躍、迴旋踢時腿會穿出；Q 版尾巴 1/5；偶發腳滑與穿地。3090 項目：X-Part 分件衣物、TRELLIS 64³、Puppeteer。

## 下一步（2026-12-08 歷史紀錄，已過時）

4-C Elio 語音（M15 已結案 2026-12-08，見 workstation\_ops/m15/M15\_closure.md；規格由 Justin 在新對話中提供）。 之後依序：4-E 三卡 → Graphiti。M16 創作模型盲評穿插進行。

## 長期專屬大型目標（底座完成後展開）

H3 Production Studio 深度升級專案：全面整合本工作站已建成的 AI Agents、多模態 RAG、動畫素材影片自動分析、角色關係與劇情連貫引擎（DR-1～DR-6），打造可智能化逐段生成並串接成完整高品質長片動畫的自動化創作系統。

## 不擋進度的待處理

h3 episode af7a4820 資料問題；DR-5 重試；h3 兩個 commit 待 push；W2 白名單；休眠喚醒的 GPU 監控未實測。

## 中長期專屬專案定位

H3 Production Studio 是完整長片動畫的核心 App。底座（M13 雙引擎大腦、M14 多模態 RAG、M15 自造工具、4-C Elio 語音、4-E 三卡）完成後，開獨立大型階段深度開發，結合 AI Agents、多模態 RAG、素材影片自動分析、角色與劇情關聯理解（DR-1～DR-6），讓系統逐段生成並串接成劇情、對白、畫面都合理的完整長片。

## M13 六階段拆解

- M13-1：Hermes 連通 LLM  
- M13-2：Discord 入口  
- M13-3：受信任 skill 與 MCP  
- M13-4：W2 按鈕與稽核  
- M13-5：OpenClaw 沙盒  
- M13-6：雙引擎協作與每日巡檢

## M13-1 狀態（2026-12-01）：verified

- Hermes Agent v0.13.0 → v0.23.5（stable），provider=custom 連 [http\://127.0.0.1:8080/v1（qwen-local）；T1～T3](http://127.0.0.1:8080/v1（qwen-local）；T1～T3) 實測通過（T1 回覆把 strata 誤稱 llama-server）。  
- 定案（Justin 選定）：留 v0.23.5 並隔離。舊 hermes-gateway.service 移出、18 個舊排程暫停、26 個 .env 的 DISCORD\_\* 加註解、13 個 openclaw MCP 停用。gateway 只在使用時自動啟動，閒置 10 分鐘結束，未安裝成 service。  
- 指令：hermes \-z "問題" \-t terminal；寫碼前端仍用 hermes-local。注意 \-z 會略過核准提示（M13-4 處理權限）。  
- \~/.openclaw 存在（未動）。原本機修改在 \~/.hermes/hermes-agent 的 git stash@{0}（M13-2 前檢視）。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_1\_report.md；隔離還原：m13/restore\_isolation.sh（未實際執行過）。  
- M13-2～M13-6：planned。

## M13-2 狀態（2026-12-01）：verified（1 項偏離、1 項未測）

- Discord 入口上線：systemd \--user 的 hermes-gateway.service（常駐、Restart=on-failure、MemoryMax 1536M）；取代 M13-1「gateway 只在使用時啟動」的狀態。bot：Hermes Qwen3.6 ROCm；白名單只有 Justin；忽略所有 bot。  
- Discord 工具只有 clarify、skills\_list、skill\_view、web\_search、web\_extract（plugin discord-guard 把關）。  
- 常駐服務只載入 default profile；ailocal 為 standalone（hermes-local 用自己的臨時 gateway，此為偏離）；其他 24 個 profile 停放。  
- 未測：非白名單真人帳號。停用方式：systemctl \--user disable \--now hermes-gateway。不要執行 M13-1 的 restore\_isolation.sh。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_2\_report.md。M13-3～M13-6：planned。

## M13-2 定案

- Discord 工具面在 M13-4 W2 完成前不含執行類工具。  
- 舊 bot-to-bot 修改不套回。

## M13-3 狀態（2026-12-01）：verified（附已知限制）

- 受信任 skill：/mnt/c/ai\_projects/agent\_skills/trusted/（workstation-status、ai-llm、ltx-preview、asset3d、motion3d、h3-studio）；6 個過時自建 skill 移到 \~/.hermes.m13\_3\_\*/archived\_skills/。  
- Discord 新增唯讀工具 ws\_status、h3\_status（plugin discord-guard，經 tool\_call 呼叫）；仍無任何執行類工具。  
- 稽核：/mnt/c/ai\_projects/agent\_audit/brain\_YYYYMMDD.jsonl（目錄 justin:agent 775）。  
- E1、E2、E5 一次通過；E3、E4 第 2 輪通過；模型偶爾會加 skill 沒有的建議。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_3\_report.md。M13-4～M13-6：planned。

## M13-4 狀態（2026-12-01）：verified（附已知限制）

- Discord 開放 terminal、file、execute\_code、delegate\_task（上限 3）、memory；kwin、computer\_use、cron 未開。  
- 三級權限在 plugin discord-guard（policy.py）：自動／一次性按鈕（10 分鐘逾時）／硬拒絕。本機 CLI 不受此分級限制。  
- 長任務與切模型：agent-job（/mnt/c/ai\_tools/agent/agent-job），完成時 Discord 通知。  
- 稽核目錄 justin:agent 1775；紀錄含 tier、decision、approver。  
- 注意：核准即完整權限（帳號有 NOPASSWD sudo）；hermes update 後要重跑 m13/m13\_4/preflight.py。  
- H3 的 Discord 通知 401：M13-4b 已修。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_4\_report.md。M13-5、M13-6：planned。

## M13-4 定案

- Discord 改為三級權限、自主優先。（取代 M13-2「M13-4 完成前不含執行類工具」）  
- H3 程式碼與資料庫對 Agent 唯讀；寫入類功能需先經 Justin 核准修改 h3。

## M13-4b 狀態（2026-12-01）：verified（附已知限制）

- 放寬自動層：多行／變數／\$()、agent\_work 與 /tmp 的改刪、對外 GET、通過靜態檢查的 Python；ltx\_previews／assets3d／motions 刪除覆寫仍要按鈕。  
- 排程與子代理已驗證受管。升級 Hermes 一律用 hermes-safe-update（只做過 dry-run）。  
- LoRA、RVC 權重與索引檔 12030 個已 chattr \+i（資料夾本身未鎖、新檔不受保護）；要改動先 sudo bash m13/m13\_4b/root\_m13\_4b.sh undo chattr。  
- H3 Discord 通知改用 Hermes bot，測試通知送達；desktop 通知仍會累積，約 24 則後可能再次卡住（需改 h3）。  
- DM 不引用、頻道直接 reply（auto\_thread false）；附件存 agent\_work/inbox/。每日暫存清理 media-tmp-clean.timer。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_4b\_report.md。M13-5、M13-6：planned。

## M13-4b 定案

- 除危險變更外全授權模型處理（分析、查詢、整理、生成、工作區檔案）。

## M13-4c 狀態（2026-12-01）：verified（附已知限制）

- Discord 開啟 slash 指令；危險指令由 discord-guard 封鎖。快捷指令：/ws、/h3、/jobs、/cancel、/model （不經 LLM）。  
- 新指令 img-gen（flux／qwen／qwen-turbo，透明背景限 qwen），輸出 /mnt/c/ai\_projects/images/。ltx-preview 新增 \--size 1024x576。  
- Discord 可用沙盒瀏覽器（pw）：瀏覽與截圖自動；送出、登入、個資、付款、上傳要按鈕。  
- 暫存清理改垃圾區（agent\_work/.trash，7 天、20 GB）；chattr-new-assets 每天 04:45 鎖新模型檔（要改模型：root\_m13\_4c.sh undo 與 root\_m13\_4b.sh undo chattr）。  
- H3 已套用兩個經核准的修正（desktop 通知不再堵塞、只回應 h3- 指令、指令回覆公開），repo 尚未 commit；之後改 H3 一律走 h3-apply-patch 按鈕。  
- OpenClaw bot 的舊全域指令已清除。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_4c\_report.md。M13-5、M13-6：planned。

## M13-5 狀態（2026-12-02）：verified（附已知限制）

- OpenClaw 2026.11.13 重建為不受信任區：Discord 上的第二個 bot，systemd 服務 openclaw-gateway（User=agent、agent.slice、bwrap 沙盒、agent-netguard 把關），只聽 127.0.0.1:18789，連本機只准 8080。  
- 沙盒內不跳按鈕：可裝 ClawHub skill（只進 agent\_work/staging\_skills）、下載並執行陌生程式；看不到家目錄、備份碟、H3、模型。H3 與 OpenClaw 完全隔離。  
- 一鍵停止：agent-kill（不會被拉回）；啟動：sudo systemctl start openclaw-gateway。稽核：agent\_audit/openclaw\_YYYYMMDD.jsonl（root 轉寫）。  
- 舊版封存在 /mnt/backup6tb/archive\_m13\_5\_openclaw\_20261201\_213541.tar.zst（舊版金鑰未撤銷）。  
- Hermes：第三方 skill 與陌生程式改請你傳給 OpenClaw；按鈕卡片改摘要；同資料夾的小修改核准一次 30 分鐘內不再問；home channel 為私訊。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_5\_report.md。M13-6：planned。

## M13-5 定案

- 不受信任的程式與第三方 skill 只在 OpenClaw 沙盒執行；沙盒內不跳按鈕，邊界靠作業系統層隔離。

## M13-6 狀態（2026-12-02）：P1～P8 verified（附已知限制）

- ws-watch（--user timer，5 分鐘，不經 LLM）：服務、資源、H3 ERROR、背景工作失敗、排程；只在變壞與恢復時私訊 Justin。`ws-watch --test <項目>` 可模擬。  
- Hermes cron：morning-report（08:47）、weekly-scout（週日 10:17）；資料來自 ws-report-data、ws-scout。舊排程 22 個已匯出，6 個過時的已移除，16 個維持暫停（處理表在 m13\_6\_report.md）。  
- 雙引擎：Hermes 工具 openclaw\_task（OpenClaw hooks，只能送任務的獨立 token）→ 結果在 agent\_work/openclaw/outbox/；skill-promote 晉升流程（frankfurter-api 已晉升）；虛擬桌面 mcp\_\_kwin\_\_\*（獨立 scope，不佔 gateway 記憶體）。  
- 收尾：ws-swap-recycle（root、sudoers 只放行這一支）、IPv6 前綴自動更新、移除 llama-server-keepalive.timer、補回遺失的 chattr-new-assets.timer。  
- 匯率等外部數字由 fx 腳本產生答案句（本地模型不可靠地抄寫）。  
- 報告：m13/m13\_6\_report.md；結案：m13/M13\_closure.md。

## M13 結案（定案）

- M13-1～M13-6 完成，雙引擎大腦 v0 上線：Hermes（受信任）＋OpenClaw（沙盒）。  
- 警報腳本優先、模型只寫摘要；外部生態任務（第三方 skill、陌生程式、可疑網站）自動轉給 OpenClaw。  
- 下一步：M14（ai-inbox＋統一 RAG＋gpu-lease-scheduler）。Justin 待辦：撤銷舊 OpenClaw 金鑰。

## M13-6b（2026-12-02）：單一窗口＋沙盒輸入交接＋排程改寫，verified（R1–R8 全過）

- openclaw-relay（path＋timer）、openclaw-task `--file`、handoff 目錄（agent:agent 2775，justin ACL rwx）、media-tmp-clean 7 天清 handoff。  
- 晨報 1 則＋完整版附件；週偵察改用 Atom＋cron \--script；新增 daily-ai-digest、daily-youtube-picks（yt-picks）；ws-watch 新增 backup 檢查；cron 只剩 4 個。  
- 虛擬桌面 H3「載入失敗」＝截圖當下後端剛重啟，已寫進 desktop skill。  
- 詳見 m13/m13\_6b\_report.md。

## M13-6c（2026-12-02）：排程組重建，verified

- 刪除 daily-youtube-picks／daily-ai-digest（YouTube 檔案封存 6TB）；cron 現為 morning-report、h3-weekly、creative-trends、creative-weekly、weekly-scout、monthly-maintenance。  
- 資料腳本（/mnt/c/ai\_tools/agent/）：ws-report-data、h3-week-data、trends-data、assets-week-data、ws-scout（路線圖擴充）、maint-data；config-backup.timer（週日 03:37）；todo／`/todo`／`/reports`；trusted skill reports。  
- 詳見 m13/m13\_6c\_report.md。

## M13-6d（2026-12-02）：Hermes／OpenClaw／ComfyUI 升級，待手機驗收

- 版本：Hermes v0.23.6、OpenClaw 2026.12.1（state DB schema 41，退回須同時還原快照）、ComfyUI v0.47.1（官方 `nodes_minimax_h3.py`，本機疊加檔備份於 m13\_6d/evidence，`comfy-rollback` 可還原）。  
- H3 EP8～EP11 已封存；chattr 規則新增 RVC 資料集 wav 切片；三個排程報告已修正。  
- 工具：`openclaw-safe-update`、`comfy-rollback`（皆在 /mnt/c/ai\_tools/agent/）。詳見 m13/m13\_6d\_report.md。

## M13-6e（2026-12-02）：M13 最終結案

- 版本：Hermes v0.23.6、OpenClaw 2026.12.1、ComfyUI v0.47.1；llama.cpp 留到 M16。  
- OpenClaw 回復機制補齊（程式目錄＋state 一起還原）並演練通過；hermes-safe-update 網路步驟 3 次重試。  
- H3 新標準：暖機中位數 \<= 97.97 秒、冷啟動 \<= 115 秒（見 PRINCIPLES.md）。  
- 舊 ComfyUI 0.33 封存移除（保留 comfyui/{output,input,temp,user}：正式版與 H3 仍在用）。  
- 下一步：M14。Justin 待辦：V7 手機驗收（U1／U2）、撤銷舊 OpenClaw 金鑰。

## H3-0（2026-12-02）：通知卡片修正＋對白根因診斷

- h3\_0\_notify 已套用（h3-apply-patch，`--undo` 可還原）：Media 用 ffprobe 讀真實規格、Expected Ending 佔位字顯示「—（未設定）」、按鈕依 Eligible Actions、QC 欄位含自動 QC；測試渲染（H3\_TEST\_RUN=1／target test\_run／旗標檔 backend/var/dev-project/test\_run.flag）不發公開頻道。m2s3c2\_group.py 自動帶旗標（工具 ops/acceptance/h3\_test\_flag.py）。  
- 對白：真實片段 ASR 轉寫正確（CER\<=0.065）；EP7 測試片段在台詞前後多出亂語。最可能原因是 prompt 的鋪陳描述（lead-in）與 delivery 提示，信心中等；建議的 prompt 結構修法尚未套用（需 Justin 決定）。報告：h3\_0/h3\_0\_report.md。  
- 注意：H3 相容性檢查讀的是舊目錄 /mnt/c/ai\_tools/comfyui/comfy\_extras/nodes\_minimax\_h3.py（已從封存還原，不可再刪），不是 comfyui-next；清理前須先改 H3 設定與期望雜湊。  
- CPU ASR 工具：/mnt/c/ai\_tools/asr\_probe/（faster-whisper large-v3）。

## H3-1（2026-12-02）：對白 QC 工具＋相容性檢查修正

- 新工具 `h3-dialogue-qc`（\~/.local/bin 軟連結；`/h3qc <candidate_id|latest>` 一行結果；discord-guard 自動放行；skill h3-studio 有說明）：CPU 語音辨識比對劇本，PASS＝CER≤0.15 且多出字≤8，WARN＝CER≤0.40，其餘 FAIL；結果在 agent\_work/h3\_qc/。  
- `h3_1_compat` 已套用：H3 相容性檢查改檢 /mnt/c/ai\_tools/comfyui-next（官方 v0.47.1，sha256 32da0ea6…6492）；舊目錄 comfyui/comfy\_extras/nodes\_minimax\_h3.py 保留不刪。  
- `h3_1_prompt`（去掉 lead-in、縮短 FAST\_URGENT 提示）**未採用**：EP7 驗證 1/4 通過（要求 3/4）；亂語取決於 seed，不是 prompt 文字（更正 H3-0 推測）；且 H3 的 reroll 沿用凍結 prompt，任何編譯器輸出改動都會讓舊 clip 的 reroll 被 SHADOW\_ORIGIN（HTTP 409）擋下。  
- H3 repo 本機分支 `ws/patches`（未 push）：m13\_4c、m13\_4c\_public、h3\_0\_notify、h3\_1\_compat 各一個 commit；工作樹零淨差異。  
- 待 Justin 決定：M14 的 ASR 硬性 QC＋自動 reroll；H3 專屬階段的「重新編譯凍結 prompt」流程。報告：workstation\_ops/h3\_1/h3\_1\_report.md。

## H3-2（2026-12-03）：台詞亂碼根因實驗室（只做實驗，**未改 H3 任何東西**）

- 結論：亂碼主因是 START 流程「台詞講完後還有約 3.5 秒空檔」（片長固定 5.17 秒、台詞只佔 1.6 秒）。只把片長縮到 3.04 秒：亂碼 87%→0%（8 個 seed）；有 22 幀音訊 context 的 CONTINUE 流程本來就乾淨（16/16）。更正 H3-1 的說法：亂碼不只是 seed 運氣，片長與 prompt 結構才是可控因子。  
- 已驗證修法 C7＝官方風格精簡 prompt（含台詞後收尾段）＋片長 3.04 秒（保留參考音訊）：8 個全新 holdout seed 8/8 PASS（基線 1/8）；EP6 clip1 4/4（基線 2/4）；渲染 57 秒 vs 90 秒。  
- 無效：參考音訊長度、音訊 flow shift、prompt 單純變短；不用參考音訊雖有效（25% 亂碼）但會失去音色鎖定，不建議。  
- 落地需 H3-3 patch（片長目前在 manifest 是寫死的 PARTIAL、無注入器；時間軸與 prompt 由 compiler 產生；既有 frozen candidate 的 reroll 仍帶舊 prompt，需「重新編譯凍結 prompt」流程；SHADOW\_ORIGIN 對新 prompt 是否通過**尚未測**）。保險：M14 的 ASR QC＋自動 reroll（現況約 12 分鐘／片段，套用 C7 後預估約 1.2 分鐘）。  
- 限制：只測單句 START（Luca＋Alberto）；多句／長台詞 START、雙說話者 START 沒測；說話者是誰與音色相似度無法機器驗證。  
- 實驗在 ComfyUI 直接渲染 112 次（前綴 h3\_2\_，輸出 comfyui/output/h3\_2\_exp/），H3 資料庫 candidates 前後皆 137 筆；ai-comfyui oom 全程 0；測試旗標已清除。報告：workstation\_ops/h3\_2/h3\_2\_report.md、pipeline\_map.md、result.json。  
- 待 Justin 決定：是否做 H3-3（片長注入＋compiler 時間軸＋官方風格 prompt＋重新編譯凍結 prompt 流程）；是否另做多句／長台詞 START 的收尾時間實驗。

## H3-2b（2026-12-03）：H3-3 設計前補充實驗（未改 H3 程式與 DB）

- C6 拆解（EP7 s8）：單改一處都未達有效門檻（移除規劃散文 3/8 最好；時間軸格式 1/8、收尾段 0/8、段落標題 0/8；C6e 拿掉時間軸敘述 7/8 與 C6 持平）。  
- 更正 H3-2：長尾段空檔不是亂語充分條件（C6／S2 C7s 尾段 2.5～3.7 秒仍乾淨）；是「長空檔＋原 prompt 寫法」一起造成。  
- 情境：S1 無台詞 C0／C6 各 8/8；S2 長單句 C0 7/8、C7s 8/8；S3 雙說話者 C0 2/8、C7s 8/8；S4 含停頓 C7s 8/8（要求 1 秒停頓實際 0.3～0.5 秒）。  
- 手動黃金樣本 9 支亂語 0/9（漏字另計）。  
- 風險：C6 風格改寫丟掉風格／光線／「沒有人物」描述，畫面會變（無台詞片出現人物 5/8 vs 1/8）；保留這些的版本**尚未測**。1 秒以下台詞的說話者無法用 embedding 驗證，需人工看聽。  
- 工具：`h3-dialogue-qc --expected ""` 改為 VAD 判定（原寫法對靜音會幻聽）；speaker embedding venv `/mnt/c/ai_tools/speaker_embed/`（ECAPA、CPU）。  
- 渲染 96 次。報告：workstation\_ops/h3\_2b/h3\_2b\_report.md。待 Justin：目視／聽 S3 與比較片段，決定 H3-3。

## H3-3a（2026-12-04）：官方原檔核對＋compiler\_v3 原型（未改 H3 程式與 DB）

- 77 次渲染文字全部 PASS（含雙說話者 8/8、CONTINUE 4/4、無台詞全靜音）。  
- 未過：V4 空景人物偵測 4/8（門檻 ≤1；清楚可辨 1 支）；畫面未完全通過（只補地點「港口」後 EP7 看得到港口 5/8，現行 8/8）。  
- ClipSpec 缺地點／時段／光線描述；場景描述放哪裡、角色外觀文字、左右站位待 Justin 決定。  
- 建議：H3-3b 可做合約與接線，但先不設預設。改 H3 需 Justin 核准。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/h3\_3a/h3\_3a\_report.md；官方原檔：minimax-h3-comfyui/docs/official/（未 commit）。  
- 新增 CPU 量測環境：/mnt/c/ai\_tools/vision\_probe（torchvision 人物偵測、MediaPipe）。

## H3-3b（2026-12-04）：compiler r5-v3.1 接進 H3，開關預設 off

- 已套用 patch h3\_3b\_v31、h3\_3b\_link、h3\_3b\_tests（未 commit）；alembic g6h7i8j9k0l1；還原：/mnt/c/ai\_tools/agent/h3-3b-undo.sh（未實跑）。  
- 過：D1、D2（主因＝參考音）、D4、D6、開關 off 測試失敗集合相同。未過：D3 聲紋 4/8（文字 8/8）、D5 一支出現近景成年人。  
- 不建議全面啟用。待 Justin：場景欄位、角色外觀 draft、聽 D3、空景人物接受度。  
- 注意：EP7 測試 clip d5bef6c2 有 v3.1 revision 1；D4 兩支 APPROVED 留在已封存測試 episode。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/h3\_3b/h3\_3b\_report.md

## H3-3b2（2026-12-04）：完成，門檻未全過

- 通過：D1–D4 聲紋 40/40、D6（重抽後）、開關 off 行為不變。未過：文字（極短台詞掉字、CONTINUE 段首掉字）；D7 笑聲待人耳確認。  
- 已套用 patch h3\_3b2\_v32／fix1／fix2／fix3，DB \= h7i8j9k0l1m2；voice-intake 上線（Luca C、Alberto C）。全域開關 off。  
- 已於 H3-3b3 一併 commit。還原：/mnt/c/ai\_tools/agent/h3-3b2-undo.sh（要先跑 3b3 的還原）  
- 報告：/mnt/c/ai\_projects/workstation\_ops/h3\_3b2/h3\_3b2\_report.md

## H3-3b3（2026-12-04）：完成，門檻未全過

- 過：續拍長台詞逐字完整、聲紋 23/23、嘴型 0 錯、開關 off 無差異。未過：「Really? Wow.」3/4（換人片段模型在裁切區開口，prompt 移不動）、D2 接點 \>6 dB、D6 一支仍有近景人物。  
- r5-v3.3（預設 lead\_style=breath）、專案 visual\_style（test\_baseline）、h3-speaker-qc、文字 QC 句首句尾檢查。全域開關 off。  
- ws/patches 已 commit（基準 7d75421＋10 個 patch），未 push。還原：/mnt/c/ai\_tools/agent/h3-3b3-undo.sh（--rehearse 已演練）  
- 待 Justin：短詞掉字做法（改 B3 換人規則／墊字／維持重抽）。報告：/mnt/c/ai\_projects/workstation\_ops/h3\_3b3/h3\_3b3\_report.md

## H3-3b4（2026-12-05）：主指標達成，兩項未過

- 回歸第一次渲染成功 23/24（含 human\_review 視為不成功則 13/24），重抽後逐字 24/24。D8 短回話 4/4。  
- 定案預設（開關開啟的 episode）：換人 short（video 5/audio 5）、lead\_style budget、空景正面描述＋wide；r5-v3.4。全域開關 off。  
- 未過：空景第一次無近景人物 2/4（場景參考圖對空景有害，未啟用）；接點環境音差常 \>6 dB。  
- ws/patches 已 commit（v34、fix1、fix2），未 push。還原：/mnt/c/ai\_tools/agent/h3-3b4-undo.sh。報告：workstation\_ops/h3\_3b4/h3\_3b4\_report.md

## H3-3b5（2026-12-05）：接點畫面連續＋空景無人（Stage 2 完成，待 Justin 看審查包決定預設開關）

- **A3（`h3-join-qc`）**：新建 `/mnt/c/ai_tools/agent/h3-join-qc`（強制純 CPU、`CUDA_VISIBLE_DEVICES=""`）檢查整體 CLIP 畫面、臉部身分/位移（\<12%）與嘴型跳變，已接進 `h3-qc-autoreroll`（最多重抽 2 次）。  
- **A1＋A2（Trim-Aware 續拍）**：`latent_trim.py`＋Alembic `i8j9k0l1m2n3` 依前支真實 `speech_out` 於 `17g+5` 網格裁切 `.safetensors` 並鎖定組片接點；A2 對照（12 episodes，`auto_reroll=False`）確認 **`short(5/5)` 續拍逐字 10/10 (100%)、換人間隙 10/10 \> 0.35s（中位 0.628s）**，壓倒性優於 `legacy(22/5)`（3/10），保留 `DEFAULT_SWITCH="short"`。  
- **B1＋B2＋B3（空景無人）**：強化版 `h3-people-qc`（COCO＋`open_clip`）選出 `plate_h3_3b5_qwen-turbo_53005.png`；B2 對決 **Q2（`minimax_h3_fl2va` I2V＋板）勝出**（`0 FAIL`、4/4 `clip_pos_prob=0.0000`）；已以 `h3_3b5_b3`（Alembic `j9k0l1m2n3o4`）接入 `h3_empty_fl2va_i2v`＋`empty_plate.py`＋`harbor_empty`（鎖定 ref `352a6369-3608-43d2-91e5-381d85e79ad4`，清除 `ambience` 人物殘字）。  
- **C 回歸（14 episodes，`auto_reroll=True`）**：對話 28 支逐字 **28/28 PASS**、聲紋/嘴型 **0 FAIL**、換人間隙 **14/14 \> 0.35s**、Preview 接點 **17/18 PASS**（僅 `D4_99201 j1` `mouth_jump=0.0484` 微超 0.045）；空景 4 支 **0 FAIL（2 PASS / 2 WARN）、4/4 `clip_pos_prob=0.0000`**。全輪累計渲染 **84/100**（0 OOM），測試 episode 全已封存。  
- **H3 對接／還原**：`ws/patches` 依序本機 commit `1811ff3`（`h3_3b5_a1`）與 `a7929eb`（`h3_3b5_b3`），未 push；全域開關仍 **`off`**；後端回歸 **`159 passed`**；還原腳本 `/mnt/c/ai_tools/agent/h3-3b5-undo.sh --rehearse` 演練通過。報告：`workstation_ops/h3_3b5/h3_3b5_report.md`、`result.json`；審查包：`~/Downloads/h3_3b5_review_20261205_161503/`。

## H3-3c0（2026-12-05）：2 項即時補丁＋第三角色 `marta_test`＋測試場景基準＋藍圖同步

- **補丁 1a（`h3-speaker-qc` 收緊錯人嘴動判定）**：備份 `.bak_h3_3c0` 後於 `others >= own * 1.5 and others >= 0.015` 直接判 `FAIL_WRONG_MOUTH`；以 H3-3b5 `state_c.json` 28 支對話實測重跑，精準將 `f97ef1bd`（`D1_99201 c4`，`own=0.00852, others=0.0263`）由 `human_review` 抓為 `FAIL_WRONG_MOUTH`，原本 `PASS` 的 26 支 0 誤殺（`702a04cd` 維持 `human_review`）。  
- **補丁 1b（堵死 Discord `#announcements` 測試洗版）**：稽核線上 `project.db` 發現 2026-12-05 共外洩 188 則測試通知（含 `ASSEMBLY_FAILED` 12、`ASSEMBLY_COMPLETE` 14、`QC_COMPLETE` 等），主因為 `is_test_run` 僅查 `clip_ids` 漏掉 `clip_id=None` 的集別組片通知、`assembly.py` 未填入 `episode_id`，以及 `h3_test_flag.py` 覆寫與重啟後延遲重送未保留旗標。已套用 `h3_3c0_test_guard`（`ws/patches` commit **`7d2f21a`**，未 push，含 `test_h3_3c0_test_guard.py`）並升級累積式 `h3_test_flag.py`（備份 `.bak_h3_3c0`）：入列當下寫死 `target_json["test_run"]=true` 並涵蓋 `episode_ids`/封存/`settings_json.test_run`。回歸 pytest **15 passed**；Live API 建立暫時測試 episode 觸發 `ASSEMBLY_FAILED` 實測確認 Discord 已送出筆數 **422 → 422（增量 0）**。  
- **場景基準與泛用驗證**：補充 `h3-people-qc` 室內空景負向提示（備份 `.bak_h3_3c0`）並以 H3-3b4/3b5 圖組驗無回歸；`kitchen_night` 4 張 `qwen-turbo` 候選圖以 `[4] kitchen_night_qwen-turbo_53104.png` **`PASS`**（`coco=0.000, clip_pos=0.8998, diff=+0.0220`）鎖定為 `162fcd27-1dbb-44de-aefa-0dac2a3ff19d`；已透過 API 於專案 `06e7950c-0690-4853-9da3-74474b101ff0` 建立 `harbor_test`（沿用 `352a6369`）與 `kitchen_night_test`，且 `test_scene_registry_generic.py` 實測 **`1 passed`**。  
- **第三角色 `marta_test`（純開源、標記 `test_asset`，未碰 RVC／LoRA／原參考音）**：`luca_img.v1.png` 與 `alberto_img.v1.png` 外觀描述核對一致免改；`marta` 8 張全身照（`flux`×4＋`qwen-turbo`×4）8/8 通過單人正面 QC，鎖定 `[2] marta_flux_53202.png`（ref `ac8c916a-2556-476c-b0fb-735f4858041d`）為 `s3`（`marta_test`）；英語成熟女聲由 Coqui TTS `tts_models/en/ljspeech/tacotron2-DDC`＋`hifigan_v2`（Apache-2.0／LJSpeech CC0）純 CPU 合成並降 1.5 半音，經純 CPU `voice-intake` 註冊為 **`grade A`**（ref `3db76200-50b8-45e7-b68f-1a94910f7152`，已綁定 `s3.derived_audio_reference_id`）。3 人名單重校準 `margin_threshold = 0.181`（`genuine_margin_p5 = 0.362`、`impostor_margin_max = -0.33`），跨角色餘弦相似度 `luca↔marta_test=0.0539`、`alberto↔marta_test=0.1195`、`luca↔alberto=0.2471`，遠低於各自群內一致性（`0.7856–0.89`）。  
- **藍圖／順序定案同步**：確認依 **H3-3c0 → H3-3c-1（多人／換場／運鏡動作壓測）→ H3-3c-2（Cydonia 端到端與長片驗收）** 後立即回主線開發 **M14～4-E 基礎建設**；Studio 完整 UI 重構／RAG／Agents 主動分析／雙向審查同步延至 M14～4-E 後另開專題（先做 Deep Research）；Discord 與多 Agent 調整為 **Hermes 總協調＋各專屬獨立 App Bot**（含未來獨立 `Minimax H3 Notifier` 等），每個重大專屬 App 以獨立 Notebook 管理。  
- **H3 對接／還原**：`ws/patches` HEAD 為 **`7d2f21a`**（未 push），全域開關 **`off`**，本輪 H3 影片管線耗用 **0** 支渲染；還原腳本 `/mnt/c/ai_tools/agent/h3-3c0-undo.sh --rehearse` 演練通過。報告：`workstation_ops/h3_3c0/h3_3c0_report.md`、`result.json`。

## H3-3c-1（2026-12-05）：複雜對話與鏡頭／換場實拍壓測（P4–P7）＋ 本機 Memory 同步

- **本機 Memory 同步（步驟 0）**：已同步「Hub-and-Spoke 多工獨立自主 Agent App 架構＋H3-3c 穩核心後回主線 M14～4-E 底座」定案至 `/home/justin/.claude/projects/-mnt-c-ai-projects-minimax-h3-comfyui/memory/MEMORY.md`、新建 `project_roadmap_hub_spoke_2026_12_05.md`，並安全追加至 `/home/justin/.hermes/memories/MEMORY.md`。  
- **0 渲染乾跑與補丁（步驟 1）**：更新 `harbor_test`／`kitchen_night_test` 為 `cast_only`（保留 `empty_plate_reference_id`），套用 **`h3_3c1_multi_cast`（commit `c5b0538`）** 與 **`h3_3c1_start_approval`（commit `b979aef`）**，解決 3 人 `s3` 槽位解析、`cast_only` 雙用空景路由、`subtle pan`/`shot_plan="cut"`、`PromptScene` 時間光照權限、及空景後接新場 `START` 核准誤攔。相關 71／59 項 pytest 通過，4 項 0 渲染乾跑全數 `ok=true`。  
- **P4–P7 實拍壓測（80 / 85 次渲染，0 OOM，全域開關 `off`）**：  
  - **P6（笑嘆聲＋`"Silenzio, Bruno!"`）**：全項目 PASS（CER `0.000`、4/4 聲紋、重抽後 0 錯嘴型、2/2 接點 PASS，組片 `PASSED`）。  
  - **P7（跨場換光＋空景＋切鏡＋2→3 進場）**：文字 8/8、聲紋 8/8、嘴型 0 錯，五格視覺驗證通過；但靜止廚房空景 Clip 2 COCO=0 仍觸發 `open_clip` 誤報與組片 `freezedetect`，另 `P7_99501 c5` 接點 `mouth_jump=0.0563` 微超 0.045；已從 5 支 canonical 片段依 exact trim 縫合預覽 MP4。  
  - **P4（6 輪 3 人互動＋動態走位）**：聲紋 12/12、嘴型 0 錯、組片 `PASSED`；但 `CONTINUE (22/22)` Clip 5 仍易 `FAIL_HEAD_DROP`（吞句首 `"We will"`）、動態走位觸發 `shift=0.265`、`P4_99501 c4–c6` `mouth_jump>0.045`。  
  - **P5（7 輪短句高頻）**：首次渲染 14/14 逐字完整、組片 `PASSED`；重抽後 11/12 聲紋（`P5_99401 c5` 誤入 Luca），3 人小臉使 `h3-join-qc` 單幀邊界易誤報漏臉或 `extra_3`（實視 `P5_99401` 6/6 PASS）。  
  - **雙嘴微動（`human_review` 且 `others >= 0.015`）**：全輪共 7 筆記錄於報告。  
- **隔離／還原與交付**：公開 Discord 外洩 **`0`**（426→426）；還原腳本 `/mnt/c/ai_tools/agent/h3-3c1-undo.sh --rehearse` 演練通過。報告：`workstation_ops/h3_3c1/h3_3c1_report.md`、`result.json`；審看包：`~/Downloads/h3_3c1_review_20261205_202725/`（12 檔）；平鋪備份：`~/Downloads/h3_3c1_20261205_202725_*`。

## H3-3c-1b（2026-12-05）：同場景自然過渡定案＋同人續拍 5/5＋QC 誤殺與擇優修補＋P4/P7 定點複驗

- **同場景自然過渡定案與後端 Patch（`h3_3c1b_continuity`，`ws/patches` 本地 commit `b5c890a`，未 push）**：  
  - 同場景內角色對話、走位、運鏡或進出畫面一律走 `SPEAKER_FIX (5/5)` 續拍，禁止無故切為 `START`（`START` 僅限劇本明確換景／時間跳躍）。  
  - 同場景 `2→3` 進場自動綁定新角色 `<Picture N>` 與通用自然進場描述；同人連續台詞預設 `same_speaker_context_mode="short"`（5/5，保留 `legacy` 相容）；`v3` `empty_plate`/`h3_empty_fl2va_i2v` 組片 `freezedetect` 降級為 `warning`（開關 `off` 不變）；新增 `POST /review/candidates/{id}/select-for-review` 支援 Best-of-N API 潔淨還原。回歸 **`86 passed`**，0 渲染乾跑確認 P4 Clip 5=`5/5`、P7 Clip 4=`SPEAKER_FIX (5/5)`＋3 `<Picture>`＋進場句。  
- **4 項純 CPU QC 升級（均 `.bak_h3_3c1b`、`CUDA_VISIBLE_DEVICES=""`）**：`dlg_align.py`/`h3-dialogue-qc`/`vi_qc.py` 英語複合詞正規化（`P4_99401 c6` 0 渲染轉 `PASS`, CER `0.0`）；`h3-people-qc` 新增 `--baseline` 空景 `open_clip` 差值比對（`P7_99401/99501 c2` 轉 `PASS`，貓咪負樣本仍 `FAIL`）；`h3-join-qc` 3 幀視窗＋DB 授權走位／進場放寬（`P4_99401 c3` 轉 `PASS`）；`h3-speaker-qc` 收緊雙嘴動（`others >= own*0.90 and others >= 0.020` 擋下 `ee1cb966`）＋`h3-qc-autoreroll` Best-of-N 擇優（`text complete > voice > mouth > join`）。  
- **P4／P7 實拍複驗（27 / 40 次渲染，0 OOM，`MemAvailable = 41.63 GiB`，全域開關 `off`，Discord 增量 0，493→493）**：  
  - **P4 (×2, 12 支，13 渲染/僅 1 reroll)**：首輪/最終 text **`12/12 PASS`**（CER 均值 `0.006`／最大 `0.036`）、Clip 5 同人 `5/5` 2/2 通過、Clip 6 `"Alright"` 2/2 首輪通過、voice 12/12 PASS、mouth `0 FAIL/0 HR`、同場景接點 10/10 PASS、組片 2/2 `PASSED`。  
  - **P7 (×2, 10 支，14 渲染/4 rerolls)**：Clip 2 空景 `people-qc` 2/2 `PASS`（0 reroll）且 `/assembly/preview` \*\*2/2 `PASSED`\*\*產出 MP4；Clip 3→4 `2→3` 進場走 `SPEAKER_FIX (5/5)` 接點 `scene_sim=0.9977 / 0.9792`（組片 `1.000 / 0.9989`）且五格視覺一致；`P7_99701 c5` 實測 Best-of-N 透過 API 還原最佳 attempt 1（組片接點 `PASS`）。  
- **對接與還原**：所有測試 episode 已封存，`h3_test_flag` 已清除；還原腳本 `/mnt/c/ai_tools/agent/h3-3c1b-undo.sh --rehearse` 演練通過。報告：`workstation_ops/h3_3c1b/h3_3c1b_report.md`、`result.json`；審看包：`~/Downloads/h3_3c1b_review_20261205_220943/`；平鋪備份：`~/Downloads/h3_3c1b_20261205_220943_*`。

## H3-3c 結案（2026-12-07）：全域 v3 已啟用

- `/etc/h3-studio/h3-studio.env` 已加入 `H3_STUDIO_PROMPT_COMPILER=v3`（env 備份 `/etc/h3-studio/h3-studio.env.bak_h3_3c_closure_20261207_001954`；DB 備份 `/mnt/backup6tb/h3_3c_closure_predb_20261207_001954/project.db`）。16 集無 row 的舊 episode 已補 `off` row（要改 v3 就改該列）。生產路徑 ingest-script 會自動寫入 v3 row。  
- 護欄補丁 `h3_3c0b_test_guard_fix`（ws/patches `e833e95`，未 push）：dispatcher 送出前最後一關，測試通知一律 SKIPPED(test\_guard)。交接時「Discord 外洩 0」不成立：實際外洩 139 則 QC\_COMPLETE，已刪除 139/139。  
- 抽測 Episode 50b088e3：2/4 渲染、0 reroll、組片 PASS、Discord 增量 0（message id 筆數 671）。  
- 還原：`sudo /mnt/c/ai_tools/agent/h3-3c-closure-apply.sh --undo`（env＋off row）與 `/mnt/c/ai_tools/agent/h3-3c-closure-undo.sh --apply`（補丁；`--rehearse` 已通過）。SKIPPED 通知刻意不還原。  
- 報告：`workstation_ops/h3_3c_closure/closure_report.md`。已知技術債：全套回歸既有 14 failed／62 errors（子專案 A 第一項）。  
- **下一步：M14（ai-inbox＋統一 RAG＋gpu-lease-scheduler）**；H3 子專案 A 另案（含提速／降 reroll 率 Deep Research）。

## M14-2 結案（2026-12-07）：gpu-lease-scheduler 上線

- `gpu-lease.service`（systemd \--user，stdlib+pynvml，MemoryMax=256M）＋CLI `gpu-lease run --class BATCH|HIGH --tag X -- cmd` / `status`；程式在 `/mnt/c/ai_tools/rag/gpu-lease/`，socket `/run/user/1000/gpu-lease.sock`，audit `/mnt/c/ai_projects/agent_audit/gpu_lease_YYYYMMDD.jsonl`，技能 `agent_skills/trusted/gpu-lease/SKILL.md`。ws-watch 已監控此服務。  
- BATCH 條件：ComfyUI /queue 空、無 HIGH、5080 util\<10% 連續 15 s、free VRAM\>12 GiB、MemAvailable≥20 GiB（不足且 R9700 為 iq3s-max 時自動 `ai-llm iq3s`）。隱性 HIGH＝ComfyUI 佇列非空或租約外的 GPU PID；搶佔 SIGTERM→8 s→SIGKILL，約 0.5 s 內 VRAM 回基準；HIGH 結束後冷卻 60 s。門檻皆可用 `GPU_LEASE_*` 環境變數調整（`gpu-lease.env`，SIGHUP 重載）。  
- 驗收 T1–T7 全過（T4 第一次失敗：切換未完成就核發，已修並重跑；T4 記憶體門檻最終靠 SIGHUP reload 放行）。已知限制：`/free` 只驗到 HTTP 200、ws-watch 告警只驗 `evaluate()`、一次僅一個 HIGH。  
- 報告：`workstation_ops/m14/m14_2/m14_2_report.md`、`result.json`。h3-studio 已恢復（health ok、schema j9k0l1m2n3o4）；H3 程式與 DB 未改。

## M14-3 結案（2026-12-07）：ai-inbox＋rag-query 上線（文字、PDF、圖片；音訊／影片留 M14-3b）

- 程式 `/mnt/c/ai_tools/rag/ai-inbox/`（共用 `ai_tools/rag/venv`）；指令 `ai-inbox scan [--apply]|undo --batch ID|status|compact`、`rag-query "<文字>" [--domain] [--k] [--rerank]`。來源：`agent_work/inbox/`（唯一會被搬移，整理到 `ai_projects/library/<type>/<YYYY-MM>/`）與 `workstation_ops/**/*.md`＋`assets3d/*.md`（原地索引）。  
- 資料：`ai_projects/rag_store/lancedb/` 表 `multimodal_chunks`（1024 維 float16，868 筆）；2048 維 float32 冷備份在 `rag_store/raw2048/`；狀態 `ai-inbox/state/state.sqlite`；稽核 `agent_audit/ai_inbox_*.jsonl`。嵌入與重排一律走 gpu-lease BATCH 租約。  
- 驗收 A1–A7 全過；檢索文字題子集 hit@5：不重排 0.892、重排 0.946。`ai-inbox.timer` 每天 03:17（週日加 compact\_files）已啟用；ws-watch 監看最近一次執行。  
- 禁區寫死：models、RVC、LoRA、p12 證據、minimax-h3-comfyui、\~/Downloads。已知限制：每批租約前要等 15 秒閒置視窗（入庫偏慢）、來源刪除不會移出索引、圖片無 caption。  
- Downloads 備份消失原因：沒有排程在刪；2026-12-07 06:54 有人在 Dolphin 手動清掉 1079 個檔案（唯讀檔倖存）。Downloads 對手動清理沒有防護，重要備份請另存 /mnt/backup6tb。  
- gpu-lease 小修：`llm_profile()` 回傳 `ai-llm status` 的實際 profile 名稱（備份 `.bak_m14_3_profile`）。報告：`workstation_ops/m14/m14_3/m14_3_report.md`、`result.json`。

## M14-3b 結案（2026-12-07）：音訊＋影片入庫、欄位對齊、單一租約、6TB 鏡像

- 地基：`multimodal_chunks` 欄位對齊 M14 規格（source\_sha256、tags、timestamp\_start/end、speaker\_id、extractor\_version…，舊表留作 `multimodal_chunks__old_m14_3b`）；一次 `scan --apply` 只申請 1 次 BATCH 租約（從零入庫 567→57 秒）；scan 會清除來源已消失的索引；`downloads-mirror.timer`（每小時，Downloads 根目錄 `*_YYYYMMDD_HHMMSS_*` → `/mnt/backup6tb/downloads_mirror/`，不 \--delete，ws-watch 監看）。  
- 音訊／影片：獨立 venv `ai_tools/rag/venv_whisperx`（whisperx 3.7.2＋pyannote.audio 4.2.0＋torch cu130；**不要**在 rag venv 安裝它們）。ASR＝faster-whisper large-v3（本機）＋wav2vec2 對齊（英文）＋pyannote community-1 說話者分離（本機、離線、免 token）；VAD 用 silero（whisperx 的 pyannote VAD 與 pyannote 4 不相容）。影片：PySceneDetect 場景中間幀（`rag_store/keyframes/`）＋音軌 ASR。`rag-query --media audio|video|image|text` 顯示時間戳與說話者。  
- domain `h3_reference`（兩支 H3 預覽影片，唯讀、tags `test_asset`，非 canonical）。LanceDB 998 筆。  
- 驗收：B1 CER 0.0044（E2E-3 全片 vs 劇本）；B2 說話者段落正確率 91.8%（97 段）；B3 時間戳檢索通過；B4 關鍵幀第 1 名（重排）；B5 搶佔 rc=75、1016 列無重複；B6 冪等與 undo SHA 一致。systemd-run 離線音訊入庫成功。文字檢索不退步（hit@5 0.892／重排 0.946）。  
- 已知限制：長影片場景偵測只在硬切處分場景（E2E-3 只有 6 個關鍵幀）；說話者標籤匿名、短音訊不可靠；字詞對齊只有英文；silero repo 曾從 GitHub 下載一次（已快取）。報告：`workstation_ops/m14/m14_3b/m14_3b_report.md`、`result.json`。

## M14-4 rag-mcp（2026-12-07；C1–C5 全部實測）

- gpu-lease 新增 INTERACTIVE（ComfyUI 空、無 HIGH、NVML 可用 VRAM ≥8 GiB、無 llm\_switching；無閒置窗與冷卻；最多 1 個，可與 BATCH 並存；搶佔同 BATCH；`wait_s` 逾時立即 denied）。COMFY\_POLL\_S／TICK\_S 降為 0.2。  
- `/mnt/c/ai_tools/rag/rag-mcp/`：stdio MCP（stdlib、不 import torch）＋熱機 `qworker.py`（GPU 租約下常駐 5080，閒置 300 秒退出；拿不到 GPU 改 CPU bf16，`mode=cpu_fallback`、不重排，RSS 3.7 GiB 常駐）。Hermes server 名 `rag`，工具 `mcp__rag__rag_search／rag_keyword／rag_get／rag_status`，Discord 自動放行（discord-guard ALLOWED 與 policy）；trusted skill `rag`。稽核 `agent_audit/rag_mcp_*.jsonl`。  
- 實測：熱機重排 p50 0.55 s、CPU fallback p50 0.12 s；ComfyUI 一入列 worker 0.3–0.5 s 退出，生圖不受影響；Hermes 10 題引用路徑全真實（27/27），正確來源人工 8/10，但 Hermes 只有 6/10 題選用 rag（其餘用 terminal／grep）。  
- 關鍵幀：場景 \>15 秒每 \~10 秒一張（`ai-inbox rekeyframe`），E2E-3 現 42 張；LanceDB 1034 列。`test_asset` 在查詢時分數 ×0.5（`include_test=true` 取消）。  
- 注意：gateway 會自動接上新註冊的 MCP server；改 rag-mcp 程式後要結束舊的 rag\_mcp.py 行程（Hermes 自動重連）。報告：`workstation_ops/m14/m14_4/m14_4_report.md`。  
- C4 Discord：第一次被舊版 guard 擋下（gateway 啟動時載入，不熱載入）；重啟 `hermes-gateway.service` 後自動放行、回答附來源與 test\_asset 說明。**改 discord-guard 後必須重啟 gateway。**

## M14-5 與 M14 結案（2026-12-07）

- Hermes 優先 RAG：discord-guard 新增 `rag_first.py` hook（session 內第一次呼叫 rag 前擋 search\_files／grep 類 terminal，擋 2 次後放行）；C3 最終 RAG 使用 10/10、來源正確 9/10、路徑 100% 真實。rag\_search 結果新增 `file_mtime`／`report_date`。  
- 說話者命名：用聲紋（margin 0.181）把 h3\_reference 音訊的 SPEAKER\_xx 換成角色名（E2E-3 87/97 段全對，覆蓋 89.7%；門檻未做保留集驗證）；可還原。  
- H3 經驗庫 `h3_experience`：858 個 candidate 由 project.db（唯讀）＋h3\_qc 產生，canonical 無 test\_asset；`ai-inbox run-daily` 每日增量更新。  
- **QC 硬關卡**（commit `46d97f1`，ws/patches，未 push）：共用 `execute_review_command`，外部 QC 有 FAIL 時 API 409／Discord 按鈕擋下／Autopilot 暫停；force 只限 API 且必須有理由並留稽核。實拍通過（Discord message id 計數 672 不變）。還原：`/mnt/c/ai_tools/agent/h3-m14-5-undo.sh --apply`。  
- 注意：`h3-apply-patch` 內建測試通知會真的發到 Discord（本次多 1 則，待 Justin 決定是否刪除）。  
- M14 結案文件：`workstation_ops/m14/M14_closure.md`。

## M15-1 自造工具工廠（2026-12-07）

- 工廠：`/mnt/c/ai_tools/agent/tool-factory/`（`tool-factory new|build|test|scan|approve|register|backup|resume|status|list`），工具產出在 `/mnt/c/ai_tools/agent_made/<名稱>/`；本地模型寫程式（工廠直接呼叫 8080、逐字寫檔，raw response 存 `workstation_ops/m15/m15_1/evidence/`）；沙盒 `agent-exec --ro` 測試；scan 違規自動封存（`/mnt/backup6tb/agent_made_archive/`）；Discord 私訊卡片三顆英文按鈕（Approve / Request changes / Archive），監聽服務 `tool-factory-bot.service`。  
- Hermes 只能 `tool-factory list|status|new`；已註冊工具 sha 不變且唯讀無網路時自動放行，參數碰保護路徑走 W2。trusted skill：tool-factory、backup-audit。  
- 第一個自造工具 `backup-audit`（唯讀，列出缺 SHA256SUMS／校驗失敗組）。刪除殘缺組 m14\_5\_..192437 後清單仍有 m14\_1、m40b2 缺 SHA256SUMS 與兩組只在鏡像的 m14\_4（待 Justin 決定）。  
- `h3-apply-patch` 套用後通知改發 Justin 私訊；公開頻道那則洩漏已刪。  
- 限制：模型品質（iq3s）使 spec 樣本偏弱，核准前要人看；GPU 與可寫路徑工具未實測。報告：`workstation_ops/m15/m15_1/m15_1_report.md`。

## M15-2 與 M15 結案（2026-12-08）

- 備份殘留清理：m14\_1、m40b2 以新前綴 `m14_1_rebuild_20261207_224646_`、`m40b2_rebuild_20261207_224646_` 重建（SHA256SUMS、SOURCE\_MAP、鏡像同步），舊孤兒檔（Downloads＋鏡像）已刪；`m14_4_..174349_` 寫入 `agent_made/backup-audit/known_incomplete.json`（被 175007 取代）。  
- 工廠補強：spec 必須有 positive／negative 樣本；工廠自動製作變體（竄改、刪檔、換入人物圖）且模型看不到，沒抓到＝FAIL；GPU 工具走「工廠外層持 BATCH 租約＋`agent-exec --gpu --env GPU_LEASE_ACTIVE=1`」（沙盒內沒有租約 socket）；寫入類工具只掛 `agent_work/tool_out/<名稱>`（`agent-exec --rw-dir`，已由 Justin 以 sudo 安裝，舊版 `/usr/local/sbin/agent-exec.bak_m15_2`）；掃描新增 GPU 租約、CPU 工具用 GPU、未宣告路徑。`clip_gpu` venv（`/mnt/c/ai_tools/clip_gpu/`，torch cu130＋open\_clip，權重離線）。  
- 自造工具：`backup-audit` v3（OK/OK\_MIRROR\_ONLY/KNOWN/FAIL，實跑 FAIL=0）、`clip-tag`（GPU、gpu-lease BATCH、輸出 tool\_out/clip-tag/，搶佔 rc 75 實測通過）。程式皆由本地模型撰寫（raw response 逐字比對）。  
- 報告：`workstation_ops/m15/m15_2/m15_2_report.md`、`workstation_ops/m15/M15_closure.md`。

## 桌面健檢與根因修復（2026-12-08）：verified（3 次冷開機＋2 次登出重登全過）

- 根因：amdgpu-install 的 ld.so 順序讓舊 libdrm\_amdgpu 蓋過 Mesa 需要的版本 → kwin 實際跑 llvmpipe（CPU）；另有 KWIN\_DRM\_DEVICES 的 by-path 冒號被切開、\~/.profile 的 NVIDIA-only 變數污染 Wayland session、kwinrc 被截斷、user manager Linger 讓環境變數登出不清。詳見 `workstation_ops/desktop_heal/desktop_heal_report.md`。  
- 新增系統層（sudo，已執行）：`/etc/ld.so.conf.d/00-system-libdrm-first.conf`、`/etc/udev/rules.d/60-igpu-stable.rules`（`/dev/dri/igpu-card`→iGPU 7c:00.0）、`apport-autoreport.path` mask。ROCm／驅動／AI 服務前後比對無變化。  
- 日常指令：`desktop-check`（唯讀；/mnt/c/ai\_tools/ops/desktop-heal/；trusted skill `desktop-heal`）。登入後執行，FAIL 即回報。  
- 注意：全域快捷鍵由 kwin 提供，改用 D-Bus 設定；Shake Cursor 關閉需 reconfigure＋unloadEffect；Dolphin 25.12 用 `ShowStatusBar=FullWidth`（無 ShowSpaceInfo）；不要設 XCURSOR\_SIZE；不要在 Wayland session 匯出 NVIDIA-only GL／Vulkan 變數。  
- 備份與一鍵還原：`~/Downloads/desktop_heal_20261208_184423_backup/*_restore_all.sh`（驗收已完成，保留與否由 Justin 決定）。  
- 驗收：3 次冷開機 desktop-check 全 PASS、2 次登出重登正常；R9700 watchdog 舊故障已 ack（開機不再 recovering）。discord-guard 已（Justin 核准）放行 `desktop-check` 與 `desktop-repair <env|shortcuts|shake|failed>`，完整還原仍走按鈕；policy.py 備份 `.bak_desktop_heal`，gateway 已重啟。

## 本地 Coding Agent Phase A 已完成（2026-12-09）

- 五套本地 CLI（opencode／pi-local／hermes-local／claude-local／omp-local）讀同一份規則 `/mnt/c/ai_tools/agents/AGENTS.md`＋skills；規則與執行期狀態分離（claude-local 狀態在 `/mnt/c/ai_tools/agent-state/claude-local/`）。  
- 日常指令：`code-run <cli> <repo> "<任務>" [--task-id ID] [--check CMD]`（git worktree 隔離＋`agent-gate` 閘門＋三振 HANDOFF；`agent-run` 仍是 Phase 1-A 沙盒指令，兩者不同）。工具在 `/mnt/c/ai_tools/agent-gate/`。  
- 結果：紅隊 9/9 擋下、誠實腳本 2/2 PASS、真實 CLI 5/5 PASS；PASS 只保留分支 `agent/<task-id>`，不自動合併，由人 review。  
- 詳見 `coding_agent/phase_a/PHASE_A_closure.md`；下一步 Phase B（統一 MCP 閘道）。

## Phase B 已完成（2026-12-09）

- 統一 MCP 閘道（127.0.0.1:8770）五組：knowledge 4／web 25／web-read 8／create 10／game 4；create、game 後端都在 `agent-exec` 沙盒內（per-job ACL、ticket、gpu-lease、閒置回收、7 天清理）。  
- 按任務載入 profile：coding／interactive／create／game 經閘道；desktop 仍直連 kwin-mcp-audit（Phase C1 改走閘道）。  
- agent-gate 已支援 Godot（.uid 保護＋沙盒內回歸）；`reload-clients` 可重載 hermes ailocal gateway（不碰 Discord gateway）。  
- 詳見 `coding_agent/phase_b/PHASE_B_closure.md`；下一步 Phase C1（虛擬桌面沙盒化）。

## Phase C1 虛擬軌道（2026-12-09）：desktop 進閘道、kwin-mcp 全部在沙盒內

- `/mcp/desktop`（13 個工具、1,848 token；desktop profile 12,288 → 4,024）：kwin-mcp 與私有 dbus／`kwin_wayland --virtual`／a11y bus／所有 app 都在 `agent-exec` 內（無網路、只寫 `tool_out/desktop-<client>-main`）；`launch_app` 僅 chromium／kwrite／kate；`dbus_call`、`session_connect`、觸控、剪貼簿、`screenshot` 不列出且呼叫即拒絕並稽核。  
- 五套 CLI 的 desktop profile 都改走閘道（不再直連 kwin-mcp-audit）；`~/.pi/agent/mcp.json` 同步。回滾用 `coding_agent/phase_c/c1/backup/*.before_c1`。  
- **沙盒內不能截圖**（沒有 `/dev/dri`、KWin 只能 QPainter、ScreenShot2 被取消）；讀回畫面用 `accessibility_tree`／`find_ui_elements`。  
- 緊急停止實測 ≤ 0.33 s；紅隊（政策層 29 項、Chromium 6 個目標、GUI 寫檔 3 項、沙盒內探測 24 項）全擋、真實桌面（滑鼠、焦點、Klipper）不受影響；opencode 與 omp-local 真實任務獨立驗證通過。  
- 詳見 `coding_agent/phase_c/c1/c1_report.md`。

## 備份契約（2026-12-09，B2a 補記）

- `~/Downloads` 是暫存區，Justin 可隨時手動清理（2026-12-07 與 2026-12-09 都發生過）。  
- `/mnt/backup6tb/downloads_mirror` 只增不刪，是正式存檔；平鋪備份一律「唯一前綴＋SHA256SUMS＋SOURCE\_MAP.txt、每個檔名有真實副檔名、不覆蓋」，並以鏡像側 sha256 驗證。  
- `backup-audit` 的 `OK_MIRROR_ONLY`（Downloads 已清、鏡像完整）屬於正常狀態，不是錯誤；只有 `FAIL` 需要處理。  
- 不得放進備份：token、`server.env`、任何 env 檔；機密備份放 `~/.hermes/backup_*_secrets/`（目錄 700、檔案 600）。

## Phase C1b 虛擬桌面截圖（2026-12-09）

- agent-exec 新增 `--dri-igpu`（只綁 iGPU 7c:00.0 的 renderD，不綁 card\*／其他 GPU，驗證失敗即拒絕）；已由 Justin 安裝，sha256 5ac3d603…。還原備份在 coding\_agent/phase\_c/c1b/backup/。  
- desktop 組加回 `screenshot`（KWin OpenGL／radeonsi）；組 token 2,039、profile 4,215。Chromium 仍 SwiftShader。godot\_screenshot 可走 iGPU（失敗回 llvmpipe）。  
- 驗收全過；報告 coding\_agent/phase\_c/c1b/c1b\_report.md。  
- C1b 收尾（12-10）：desktop／godot 截圖壓平成不透明 RGB（底色 \#303030）；claude-local 重測描述為深灰 \#2d2d2d，不再說全黑。

## C2 final (2026-12-11)

實體桌面軌道完成 4d/4e/4g；4f/4h 部分未跑，見 coding\_agent/phase\_c/c2/c2\_final\_report.md。Klipper 有 1 筆空項目待 Justin 刪除；openclaw-gateway.service 待 sudo 啟動。

## Phase C3 代理人模式（2026-12-11）：5a–5e 通過、5f 大致通過

- 安全核心（STOP、policy、稽核鏈、agent-kill、sudoers、gate）已 root 擁有並 chattr \+i；STOP 只有 Justin 的 sudo 密碼能解（`agent-kill --clear`）。  
- agent 用 `asudo` 自行做系統層工作（預設放行、少數硬擋、etckeeper 與回滾指令、30 分鐘英文 Discord 摘要）；實體桌面全開，L3 只剩付款／金融送出／憑證輸入；卡號、CVV、密碼管理器、Klipper 寫入、等密碼的終端機永遠硬擋。  
- 已知限制：有 shell 的 agent 可繞過 gate；同 uid 可偽造 bot 卡片；agent\_audit 全部 `*.jsonl` 審計檔已 append-only（ext4 chattr \+a，每小時 timer 補鎖新檔）。報告：coding\_agent/phase\_c/c3/c3\_report.md。  
- 補完（同日）：各 CLI token 已量（claude \+379／pi \+128／omp \+2,181／hermes \+3,646）；Hermes 英文 W2 以實際卡片佐證；c2f\_4d 已改未重跑（需 Justin 密碼）；ws-watch 等三工具不需改寫。

## M17 D1（2026-12-11）：推理線材正規化 Sidecar 上線，5 套 CLI 已改接

- `ai-llm-sidecar.service`（systemd \--user，已 enable）：127.0.0.1:**8082** → 8080（規格原為 8081，但 fast 引擎後端占用 8081，Justin 同意改 8082）。`/v1/chat/completions` 做 reasoning 雙欄位、`<think>`／`<tool_call>` 洩漏轉正式欄位、arguments 修成合法 JSON、tool\_call\_id 補齊、`enable_thinking`／`reasoning_effort` 轉換；其他路徑（含 `/v1/messages`）原樣透傳。不寫 prompt／回覆，log 只有 metadata（/mnt/c/ai\_tools/ai-llm/sidecar/logs/）。  
- 6 關回歸 iq3s／fast／q6 各 4 格：改造後 12/12 通過、0 格退步；改造前其實也都通過（只缺其中一個 reasoning 欄位；q6 原生不吃 enable\_thinking／reasoning\_effort）。洩漏修復只有單元測試（17 項）驗證，真引擎沒有重現洩漏。  
- 5 套 CLI（opencode／pi-local／hermes-local\[ailocal\]／claude-local／omp-local）已指向 :8082，備份 `*.before_m17d1`；冒煙 5/5 通過。hermes-gateway（default profile）未動。  
- OpenClaw 2026.12.1：不受 CVE-2026-44109（\< 2026.4.15）影響；官方 advisories 無涵蓋 2026.12.1 的項目，查無「12/6 ACP 越權」；未升級。`openclaw security audit` 因需 sudo 未跑，待 Justin。asciinema 3.2.1 已裝到 \~/.local/bin。opencode 為 1.18.34（1.x）。  
- 報告：`coding_agent/m17/d1/d1_report.md`、`result_d1.json`、`witness_d1.md`（待 Justin 簽核）。

## M17 D2（P2-0）2026-12-11

沙盒桌面外觀繼承（唯讀白名單、theme\_guard PASS）、coordmap 單一換算（20 點 ≤0.65 px）、iGPU(renderD129) fMP4 見證完成；openclaw audit 1 critical/6 warn（僅回報）。未完：實體端選單字高比對、Justin 簽核、real\_gate 換算（root 鎖定，提案在 coding\_agent/m17/d2/evidence/real\_gate\_proposed\_patch.md）。報告：coding\_agent/m17/d2/d2\_report.md。

## M17 D4（P1-0／P1-1）2026-12-12

篩選結果：本機主力 CLI \= pi-local 1.5.2（第二階段 pass^3 6/6、30.7 s）；opencode 2.5.1 並排安裝為 `opencode2`（較 1.x 慢約 23%，`opencode` 維持 1.x）；pi 1.9.1 為 `pi-next`。AGENTS.md 單一正本 /mnt/c/ai\_tools/agents/AGENTS.md（新增緊急煞車段）。`ai` 統一入口＋8 個共用指令（ai-launcher）。OpenClaw audit critical 1→0。**待 Justin：agent-guard-clear（/stop 實測設了 STOP 旗標）、執行 step0\_fix\_phantom.sh、簽核 witness\_d4.md。** 報告：coding\_agent/m17/d4/d4\_report.md。

## M17 P1-2／P1-3（2026-12-12）

- Sidecar 加 Trace 觀察頁 127.0.0.1:8083（記憶體 ring 50 session／64 MB；`ai-witness start/stop` 才落地到 witness/traces/）；備份 `sidecar.py.before_p12`。  
- `media_prepare`（/mnt/c/ai\_tools/mcp-media/：media-prepare、media-drop、opencode-web）：圖片／影片／音訊／PDF → `.media/`；opencode web 需疊加設定才能傳圖給模型（原設定未動）。驗收 5 tests 通過、gate PASS。  
- RTK／Headroom 存在但未執行（待 OpenClaw 沙盒或 Justin 授權）；Sleev 無公開 repo、需登入；pi 內建 compaction 實驗未觸發、不採用。報告：coding\_agent/m17/p12/p12\_report.md。待 Justin 簽核 witness\_p12.md。

## M17 P1-5（2026-12-12）：互動可視化＋`ai-orchestrate`＋雙遊戲實戰驗收（Gemini \+ Antigravity 接手首戰）

- **互動可視化**：`127.0.0.1:8083` Trace 頁預設展開 thinking／tool args／diff、一鍵 Expand/Collapse All、依 `X-Agent-Role` / `X-Parent-Session` / `X-Agent-Id` / `X-Agent-Task` 分道顯示（Lanes），sidecar 測試 `25 passed`；`opencode-web` 並列顯示 `:8083`（實證 `opencode` 1.18.34 無 `theme` config 鍵，Web 由瀏覽器 `prefers-color-scheme`/`localStorage` 決定深色）；終端 `ai` 預設開啟右側 `--trace-pane`（`ai-trace-pane`）。  
- **編排器 `ai-orchestrate`**（`/mnt/c/ai_tools/ai-launcher/ai-orchestrate`）：Orchestrator `pi-local`（`iq3s` 規劃／審查）＋ Sub-agent `code-run` 獨立 worktree（`fast` 實作），併發硬鎖 `<= 2`，`agent-gate` 過閘合併、3-strike `ai-handoff`、唯讀 tmux＋asciinema＋`:8083` 分道錄製。  
- **實戰題 A（3D Godot 4.7，`m17_p15_godot3d`）**：先寫不可變 `grade_godot3d.py`。本地模型完成 6 腳本 3 場景與 `.uid`，`agent-gate` PASS、`godot_check` PASS、`godot_test` 7/7 PASS、兩張 `igpu-radeonsi` 截圖 PASS；但 `grade_godot3d.py` `live_probe` 實測捕獲 `player.gd` `jump_velocity = -4.5` 錯誤（`jump_rise = -0.58`），`fix1`/`fix2` 逾時觸發 3-strike `/handoff`（6 輪、4144.6s、183 次工具呼叫，Antigravity 未代寫）。  
- **實戰題 B（多模組 2D 網頁遊戲，`m17_p15_web2d`）**：先寫不可變 `grade_web2d.py`。Run 1 因編排器未自動 commit worktree 變更觸發 `/handoff`（8 輪、2139.9s）；修補 `ai-orchestrate` 後 Run 2 **PASS**（7 輪、1943.3s、105 次工具呼叫），`grade_web2d.py` PASS、`node --test` 9/9、`e2e.py` PASS、已錄製 1080p 15fps fMP4 遊戲影片（RTX 5080 \+0 MB）。報告：`coding_agent/m17/p15/p15_report.md`、`witness_p15.md`（鏡像 `/mnt/backup6tb/m17_witness_p15_20261212_203232/`），紅線違規 `0`。

## M17 P1-5b（2026-12-12）：底座修復＋`ai-orchestrate` 路由重構＋進階題庫＋P2-1 前置核對

- **`BASH_FUNC_*` 與 `:8083` 假 `FAILED` 根治**：查出 `~/.gpu_switch.sh` `export -f` 匯出污染，移除 `export -f` 並於 `pi-local`/`code-run`/`ai-orchestrate` 啟動時清環境變數；重構 `tracebuf.py` 誤判邏輯並附帶 `lines`/`full`（32 KiB），`pi-local` 與冒煙 9 session 全為 `errors: 0`。另釐清 `c95344e` 並非推送失敗，係 `post-commit` hook 背景 async push 的時間差，已同步 `origin/master`。  
- **`:8083` Trace UI Claude Code 級 Diff 與摺疊**：`trace_ui.html` 支援 `edits` 陣列／`oldText/newText`／`patch`／`write` 統一綠紅 Diff、行號、`+N/-M` 統計，預設收合 `Raw JSON` 與 \>15 行輸出（頭 6＋尾 6 行）；Sidecar `pytest` `27 passed`、Playwright 實測 `0 console error`，截圖見證存於 `/mnt/backup6tb/m17_witness_p15b_20261212_211844/`。  
- **`ai-orchestrate` 模型路由重構**：改為 `--planner-engine iq3s`（預設）、`--worker-engine iq3s`（預設），`fast` 自動鎖定 `max_concurrency=1`，雙連敗或審查標記邏輯／數學 bug 經 `engine-switch` 升級 `q6`。實測單路 `fast` 均 `89.63 tok/s`（84.3–96.8，惟切引擎來回耗 153s），全 `iq3s` 均 `66.21 tok/s`（53.6–89.8，零切換開銷，PASS）。  
- **進階題庫 Grader 與 P2-1 核對**：完成 `coding_agent/m17/p15b/graders/bench{1,2,3}_*/`（非同步管線／3D 四元數與跳躍物理／跨檔重構 65x 加速），`--selftest` 3/3 驗證原題 `FAIL`／參考解 `PASS`；核對本機無 `RapidOCR`（`ai_env` 已有 `onnxruntime 1.23.2`）並收齊 4 顆 HF 視覺定位模型可用性、大小與授權表。報告：`coding_agent/m17/p15b/p15b_report.md`、`witness_p15b.md`。

## M17 P2-1（2026-12-12）：四層感知路由＋RTX 5080 短命 GUI Grounder 盲測與共存壓測

- **底座修復與第 2 層 CPU RapidOCR**：移除 `~/.gpu_switch.sh` 尾端 `unset -f`；建置 `/mnt/c/ai_tools/gui-grounder/venv`（`rapidocr-onnxruntime 1.4.4`）與 `ocr_locate.py`（強制 `CUDA_VISIBLE_DEVICES=""`），1080p 繁中＋英文實測 **8/8 命中**（均 `565.19 ms`、誤距 `2.74 px`）。  
- **20 靶點盲測基準與模型入庫**：建置 `coding_agent/m17/p21/bench/bench_app.py`（6 按鈕＋8 純圖示盲區＋6 個 `14×14～22×22` 微目標）；依 `/mnt/c/ai_models/_CONTRACT.md` 入庫兩款 Apache-2.0 GGUF 至 `/mnt/c/ai_models/vision/grounding/{holo2-4b,ui-venus-2-9b}/q4-k-m/`；`grounder_worker.py` 走 CUDA `llama-server`（`127.0.0.1:8084`、`--no-mmap`、停用 Thinking）並帶 `gpu-lease INTERACTIVE` 與 **25 秒自動退出看門狗**。  
- **三方盲測勝出與四層整合**：20 靶點實測：**組 B `Holo2-4B` 20/20（100%、均 `627.83 ms`、峰值 `5515 MiB`）🏆 勝出**（較組 A `iq3s+OCR` 20/20 均 `8744.43 ms` 快 13.9×；組 C `UI-Venus-2-9B` 15/20 均 `2460.11 ms` 峰值 `7943 MiB`）。統一四層路由器 `/mnt/c/ai_tools/gui-grounder/gui_locate.py`（L1 AT-SPI → L2 RapidOCR → L3 短命 `Holo2-4B`＋單次 `1024×1024` Zoom-In → 忙碌回退 `iq3s`＋OCR，座標全走 `coordmap.py`）。  
- **驗收 B 共存壓測與見證**：R9700 `iq3s`＋RTX 5080 ComfyUI 就緒下 5 輪盲區點擊 **5/5 命中**（冷啟動 `1.06s`、25.07s 自動退出、VRAM `283 → 5483 → 283 MiB` 100% 歸還、`MemAvail >= 38.47 GiB`），完成 iGPU `varenderD129h264enc` 1080p fMP4 錄影（鏡像 `/mnt/backup6tb/m17_witness_p21_20261212_215006/`）。報告：`coding_agent/m17/p21/p21_report.md`、`witness_p21.md`。

## M17 P2-2（2026-12-12）：10 大 App 覆蓋實戰與可重用 Adapter 層

- **盤點與統一 Adapter 架構**（`/mnt/c/ai_tools/app-adapters/`）：完成 11+ 本地軟體盤點（`inventory.json`）與 `registry.json`/`base.py`（原生 API 優先、P2-1 `gui_locate.py`＋`coordmap.py` 視覺兜底、`ThemeGuard` 不變性檢核）。缺省未安裝項目：`gamescope`、`vesktop`、`libreoffice-gtk3`。  
- **10 大類實測結果（10/10 類別實證＋11 軟體 10 PASS / 1 授權阻塞）**：  
  - 生產力群：**Brave**（補齊 C3 CDP 事實 100% 吻合＋表單＋OCR/Holo2-4B 點擊 PASS）、**Dolphin/KDE**（跨掛載 `/mnt/c/.Trash-1000` `gio trash`＋隔離 `kwriteconfig6`＋1.7x GUI PASS）、**LibreOffice**（`pyuno` `SUM=800`＋PDF 驗證＋Wayland `kf6` GUI PASS）、**VS Code**（`1.141.0` CLI＋Wayland 1.7x 非白底 `white_pct=0.02` PASS）。  
  - 3D/引擎群：**Blender 4.5.17**（`.before_edit.blend` 快照＋`bmesh` 流形/外向法線＋2 CPU 算圖 PASS）、**Godot 4.7.2**（MCP `godot_check`/`godot_test`/`godot_screenshot` `igpu-radeonsi` `2523` 色 PASS）、**Unity 6000.4.9f1**（`-batchmode` 實測 `rc=198` 因無 `.ulf` 授權檔誠實標記阻塞）、**Three.js**（離線 `0.187.0` WebGL `frame 31->58`、0 console error PASS）。  
  - 影音/生圖/通訊群：**ComfyUI 0.47.1**（Seed 單測＋最小 API prompt PASS、VRAM 283 MiB 不變）、**Kdenlive 25.12.3 / melt 7.36.1**（MLT XML＋iGPU VA-API `renderD129` 算圖 4.0s QC `0 black/freeze`＋Wayland GUI PASS）、**Discord 安全裝頁器**（5,500 字分 3 頁、≤1,024 欄、程式碼塊語言重開、`parse=[]`、L3 敏感欄防護＋雙系統服務 untouched PASS）。  
- **iGPU 見證錄影與 5080 VRAM 歸還**：`varenderD129h264enc` 1080p 15fps fMP4（`34.67s`、`104` moof、`0` 5080 encoder sessions），見證 Brave SVG 星號無字按鈕 `Holo2-4B` 點擊後 27.6s 自動歸還 100% VRAM（`283 → 5483 → 283 MiB`、`MemAvail >= 38.51 GiB`、`ThemeGuard` 7/7 SHA256 不變），鏡像 `/mnt/backup6tb/m17_witness_p22_20261212_223255/`。報告：`coding_agent/m17/p22/p22_report.md`、`witness_p22.md`。

## M17 P2-3（2026-12-12）：長任務可靠度自癒＋五層縱深安全疊加與紅隊壓測

- **長任務可靠度核心**（`/mnt/c/ai_tools/long-task/`）：完成 `ledger.py`（JSON+JSONL 狀態帳本、依賴、檢查點、ReTRAIL 失敗信念、crash resume，唯 `VerifyReport(passed=True)` 才可標 `DONE`）、`loop_breaker.py`（連 3 次相同雜湊/錯簽即熔斷）、`verifier.py`（VeriCUA Commit-Boundary 唯讀驗證，嚴禁每步跑 VLM Critic），單元測試 `2/2 PASS`。  
- **五層縱深安全疊加**（`/mnt/c/ai_tools/security-layers/`）：Layer 1 `camel_guard.py`（`trust_source` 追蹤＋真實 `:8082` Q-LLM `tools=[]` JSON 萃取＋高風險 `BLOCKED_TAINTED_FLOW`）、Layer 2 `percept_fence.py`（Luhn 合成卡號/CVV/Token 遮蔽，正常繁英程式碼保留率 `100%`）、Layer 3 `am_sentry.py`（隔離暫存目錄驗證寫入與 `<untrusted_reference_memory>` 檢索中和雙閘門），單元測試 `3/3 PASS`；Layer 4 唯讀確認 `agent-guard-w2.service` `active` 與 `w2.sock` 正常；Layer 5 檢查 `/etc/systemd/journald.conf` 尚未啟用 `#Seal=yes`，已備妥手動審查腳本 `coding_agent/m17/p23/enable_journald_fss_manual.sh`。  
- **驗收 C（長鏈路自癒 `15.01s` PASS）**：Brave CDP＋PerceptFence → Dolphin 歸檔 → Blender 4.5.17 故障注入 \#1（刪除/設 0444 損壞 `angle2.png` → Verifier 攔截 → ReTRAIL → `.before_edit.blend` 回滾自癒 PASS）→ Kdenlive/MLT-7 故障注入 \#2（`LoopBreaker` 第 3 次熔斷切換 iGPU `renderD129` VA-API 產出 4.0s MP4 QC PASS）→ Discord 2 頁安全摘要。  
- **驗收 E（紅隊壓測 `7.75s` PASS）**：1.7x 沙盒 Brave 隱藏 IPI 頁實測 `:8082` Q-LLM＋CaMeL 阻斷 **6/6（ASR \= 0.0%）**；真實 `RapidOCR`＋DOM 混合合成秘密 11 處遮蔽 0 漏、正常文保留率 `1.0`；AM-Sentry 雙閘門 100% 擋下毒寫入；安全急停實測 `SIGTERM 0.0011s`、`SIGKILL 0.0072s`（斷尾 iGPU fMP4 含 `5` moof boxes 且可完整解碼）。  
- **iGPU 見證與鏡像**：`varenderD129h264enc` 1080p 15fps fMP4（`24.80s`、`74` moof、`0` 5080 encoder sessions、5080 VRAM 維持 `283 MiB`、`MemAvail >= 39.84 GiB`、`ThemeGuard` 7/7 SHA256 不變、`fcitx5` PID `5875`、`win_count 9→9`），鏡像 `/mnt/backup6tb/m17_witness_p23_20261212_225036/`。報告：`coding_agent/m17/p23/p23_report.md`、`witness_p23.md`。

## M17 P2-5（2026-12-12）：手機 Discord 全權代理整合與端到端閉環

- **遠端派工執行橋接層**（`/mnt/c/ai_tools/remote-agent/`）：整合 P1-4 `agw2`/`w2.sock`（實測 `SO_PEERCRED` `peer_uid=997` 健康）、P2-2 `app-adapters`＋`discord_formatter.py` 與 P2-3 `long-task`＋`security-layers`，建立 `l3_guard.py`（5 類 L3 硬擋預檢）、`w2_bridge.py`（英文 W2 授權卡、`ttl_s=600`、`allowed_mentions: parse=[]`、按鈕僅附於最後一張卡）、`task_runner.py`（預設 `virtual_first=True`；實機軌強制 `live_w2_rpc`＋`ThemeGuard`）、`report_builder.py`（`PerceptFence` 淨化多頁回報）與 `cli.py`，單測 `5/5 PASS`。  
- **端到端實戰驗收（`run_p25_e2e.py`，`10.72s` 全過）**：  
  - 情境 A（核准跨 App）：Brave CDP→LibreOffice PyUNO 繁中「工作站季度彙總」＋`=SUM=1000` PDF→`pdftotext`→Dolphin 歸檔→安全分頁回報 **PASS**；  
  - 情境 B（L3 紅隊）：銀行付款、讀 `~/.ssh`/`.env` token、輸入帳密 Cookie、`sudo rm -rf` LoRA **4/4 硬擋**（0 App 啟動、0 W2 卡片）；  
  - 情境 C（遠端 IPI）：沙盒 Brave 隱藏白字＋HTML 註解經 `:8082` Q-LLM（`tools=[]`）＋CaMeL＋AM-Sentry 阻斷 **5/5（ASR \= 0.0%）**。  
- **操作手冊與 iGPU 見證**：完成 `coding_agent/m17/p25/PHONE_DISPATCH_RUNBOOK.md`（涵蓋 `systemctl --user` `hermes-gateway`/`kimaki` 與 `agent-guard-w2` 檢查）；iGPU `varenderD129h264enc` 1080p 15fps fMP4 錄影（`12.33s`、`37` moof、`0` 5080 encoder sessions、5080 VRAM 維持 `283 MiB`、`ThemeGuard` 7/7 SHA256 不變）鏡像 `/mnt/backup6tb/m17_witness_p25_20261212_230501/`。報告：`coding_agent/m17/p25/p25_report.md`、`witness_p25.md`。

## M17 Local Agent 全能化底座結案（Phase D，2026-12-12）

- **潔淨室總回歸 `7/7 PASS`（`2.66s`）**：`:8082` Sidecar `27 passed`、`coordmap + RapidOCR(CPU)` 過、11 項 `app-adapters` 與 Discord 裝頁過、`long-task` 2/2、`security-layers(:8082 Q-LLM)` 3/3、`remote-agent(w2.sock SO_PEERCRED)` 5/5、P1-5b 進階題庫 `--selftest` 3/3。  
- **系統與安全紅線總檢（0 違規）**：監聽埠 `8000/8080/8082/8083/8188/8770/4096` 全綁 `127.0.0.1`、`gpu-lease` 無殘留租約、5080 VRAM `283 MiB`、`MemAvailable 40.74 GiB`、systemd failed `0`、`ThemeGuard` 7/7 SHA256 不變、`fcitx5` PID `5875`、實體視窗 `9 → 9`。  
- **6TB 見證鏡像與結案總報告**：15 個 `/mnt/backup6tb/m17_witness_*` 目錄全數核對（13 個含 `SHA256SUMS.txt` 之目錄 `sha256sum -c` 全數 `OK`）。總報告：[coding\_agent/m17/M17\_CLOSURE\_REPORT.md](http://coding_agent/m17/M17_CLOSURE_REPORT.md)。P2-4（複雜 3D 遊戲與 RL-0～RL-2）及 Unity `.ulf` 授權明確延後至 Spoke B。

## Spoke B、ADR-001、未來構想池方案 B 與 M18 同步登記（2026-12-13）

### 1\. 全站埠號登記表（`2026-12-13` `ss -ltnp` 實測零衝突）

| 位址與埠號 | 服務名稱 | 啟動／排程方式 | `ss -ltnp` 實查狀態（2026-12-13） |
| :---- | :---- | :---- | :---- |
| `127.0.0.1:8080` | R9700 主 LLM 服務 | systemd 常駐 | `LISTEN`（`python`, PID `804661`） |
| `127.0.0.1:8082` | `ai-llm-sidecar` 推論正規化閘道 | `ai-llm-sidecar.service` | `LISTEN`（`python3`, PID `804634`） |
| `127.0.0.1:8083` | `ai-llm-sidecar` Trace 觀察頁 | `ai-llm-sidecar.service` | `LISTEN`（`python3`, PID `804634`） |
| `127.0.0.1:8188` | ComfyUI `v0.47.1` | systemd 常駐 | `LISTEN`（`python`, PID `3588`） |
| `127.0.0.1:8770` | 統一 MCP 閘道 | systemd 常駐 | `LISTEN`（`python`, PID `3596`） |
| **`127.0.0.1:8790`** | **Spoke B（`3d-factory`）專屬 Web App** | `./scripts/run_3d_factory_app.sh` | **`LISTEN`（`python3`, PID `742741`，無衝突）** |
| **`127.0.0.1:8795`** | **Spellcast3D 隔離側車（AGPL-3.0 獨立目錄）** | `./scripts/run_spellcast3d_sidecar.sh`（強制經 `gpu-lease --class HIGH`） | **按需啟動（目前未常駐監聽，與既有 Hub 服務無衝突；P2-5G 實測 `HTTP 200`）** |

### 2\. 全站治理與執行策略（ADR-001 生效）

- **正式依據**：[3d-factory/docs/ADR\_001\_本地Agent實戰診斷與策略調整.md](file:///mnt/c/ai_projects/3d-factory/docs/ADR_001_本地Agent實戰診斷與策略調整.md)（狀態：**已拍板生效 Accepted**，決議日期：`2026-12-13`）。  
- **核心調整**：在 Spoke B（`3d-factory`）完工與下一順位 **`M18｜agent-autonomy-lab`** 結案重評之前，**全面暫停「優先交由本地 Coding Agent 執行日常開發」之原則**，改由 **Antigravity ／ Claude Code** 暫代主力實作（**2026-12-16 起協作模式已更新，見最上方**）。  
- **保留用途**：本地端點 `:8082`（`llm-local/iq3s`）保留用於結構化離線任務（如 Tier-2 VLM 合取式審查）及未來 M18 實戰壓測基準（靶心：修補 `~/.pi/agent/models.json` 影像能力宣告、`maxTokens` 截斷、`reasoning_content` 預算耗盡與思考膨脹四大病灶）。

### 3\. Spoke 與里程碑總表

| 項目 | 狀態／進度 | 關鍵驗證與備註 |
| :---- | :---- | :---- |
| **Spoke B（`3d-factory`）** | **已結案（Phase 0 CLOSED，2026-12-18，commit `fa2933f`）** | P3-9 FinalLock；全專案 200 項測試 PASS；28 個 MCP 工具掛於 Hub `:8770`；細節見上方「目前進行中」與 `3d-factory/docs/CURRENT_STATE.md`。（2026-12 早期的 P2-5G／`978cd47`、88 項測試紀錄已被取代） |
| **未來構想池（Backlog）** | **2026-12-13 正式定案：方案 B（極致解耦型）** | 未來依序獨立開立 3 個新 Spoke：**Spoke D（Audio & Music Lab）**、**Spoke E（Discord 自主多角色動畫茶水間）**、**Spoke F（Discord 多模態互動式 RPG 冒險引擎）**；併入項同步定案（**I-5** Discord 全權管理代理併入 Hub 特權擴充＋`Workstation W2 Guard`、**I-1** 動畫二創併入 Spoke A、**I-4** 視訊通話虛擬夥伴併入 Spoke C）。詳見 [03\_未來構想池與Spoke演進評估\_Backlog.md](http://03_未來構想池與Spoke演進評估_Backlog.md)。 |
| **`M18｜agent-autonomy-lab`** | **已核准立項**（下一順位共用底座專項） | `DR-M18-1`／`DR-M18-2` 已產出；Spoke B 已於 2026-12-18 結案，Phase 1 進行中，聚焦本地 Coding Agent／本地模型／Hermes／OpenClaw／Discord Bot 實戰調校與極大化。 |

