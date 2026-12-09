# Phase B1：Downloads 刪檔調查＋統一 MCP 閘道骨架（2026-12-09）

## 0. Downloads 刪檔調查（只查沒改）
- **沒有任何自動機制會刪 `~/Downloads`**：`downloads-mirror`（明寫 never `--delete`，只 rsync 複製）、`backup-audit`（唯讀）、tool-factory（只寫 Downloads 備份，不刪）、`media-tmp-clean`（只處理 /tmp 與 ComfyUI temp，搬進 agent_work/.trash）、`config-backup`（只刪自己的備份暫存）；user timer／系統 timer／crontab（AI 相關項目已 DISABLED）／`/etc/cron.*` 都沒有 Downloads 刪除動作。`inotifywait` 本機未安裝，也未使用 `auditctl`；沒有觀察一個 timer 週期。
- **確定的事實**：桌面垃圾桶 `~/.local/share/Trash` 有 271 個 Downloads 檔案，`DeletionDate` 全在 **2026-12-09 09:05:23～09:06:32**（約每 2.5 秒 10 個），是使用者層級動作（桌面垃圾桶 API／檔案管理員風格），**不是 timer**。內容包含 A1／A2a／A2a-fix 備份、clip-tag 7 個原檔、tool-factory 3 檔、m15_2 134 檔等。Hermes `agent.log`、journal、Claude session 紀錄裡找不到對應動作，**實際操作者無法從現有證據確認**。
- 另有 1071 個「鏡像有、Downloads 沒有、也不在垃圾桶」的檔案，是以直接刪除（非垃圾桶）移除的，時間與操作者無紀錄可查（鏡像 `ctime` 只反映寫入時間）。
- **鏡像有、Downloads 已無的檔案共 1339 個**（268 個在垃圾桶可還原，1071 個不在）：`downloads_deleted_but_in_mirror.txt`。
- **風險**：垃圾桶內有 3 個項目鏡像沒有（兩份 `.docx`：本地多 Harness 代理架構調研、Linux AI 代理桌面管線與驗收基準；以及目錄 `h3_3c2_stage2a_review_20261206_043605`），只存在垃圾桶，清空就沒了：`downloads_trash_not_in_mirror.txt`。
- 沒有修改任何機制，修法由你決定。

## 1. 盤點
| 對象 | MCP 設定（來源） | transport／啟動 | 工具數 |
|---|---|---|---|
| opencode | `~/.config/opencode/opencode.json` | local stdio：`kwin-mcp-audit`、`pw-mcp-gated`（web） | 37＋25 |
| pi-local | `~/.pi/agent/mcp.json` | stdio：同上 | 37＋25 |
| omp-local | （無） | — | 0 |
| hermes-local | `~/.hermes/profiles/ailocal/config.yaml` | stdio：kwin、web | 37＋25 |
| claude-local | `kwin-mcp/mcp/claude-local.json`（wrapper `--mcp-config`） | stdio：kwin、web | 37＋25 |
| Hermes gateway（預設） | `~/.hermes/config.yaml` | stdio：`pw`（pw-mcp-gated）、`kwin`（kwin-mcp-hermes）、`rag`（rag-mcp） | 25＋37＋4 |
注意：接線前五套本地 CLI **都沒有 rag**，只有 Hermes gateway 有。

**工具說明 token（實測）**：對本機模型（`/v1/chat/completions`）用 OpenAI tools 格式，比較「有 tools」與「無 tools」的 `usage.prompt_tokens`：rag 4 個＝916、web 25 個＝4919、kwin 37 個＝10112；kwin＋web＝14830。這是模型模板下的實測，各 CLI 自己的包裝格式略有出入，非各 CLI 實際請求的逐一擷取。

## 2. 選型
| 候選 | 版本／授權 | 評估 |
|---|---|---|
| **FastMCP（選用）** | 4.2.7，Apache-2.0 | 原生 proxy、stdio 後端、Streamable HTTP、可掛 middleware 寫稽核，一個行程多路徑 |
| 官方 `mcp` SDK | 2.3.0，MIT | 要自己寫路由／代理 |
| `mcp-proxy` | 0.15.2，MIT | 一個行程只代理一個後端、無分組與稽核 |
| `mcpo` | 0.0.22，MIT | 轉 OpenAPI，不是 Streamable HTTP |
第三方安裝比照 A2b：Python 3.14 venv（`/mnt/c/ai_tools/mcp-gateway/venv`）、鎖定 `fastmcp==4.2.7`、**只裝 wheel（`--only-binary`，wheel 不執行安裝腳本）**、61 個套件鎖在 `requirements.lock.txt`、檢查沒有 `.pth`。

## 3. 建置
- `/mnt/c/ai_tools/mcp-gateway/gateway.py`：`127.0.0.1:8770`；`/mcp/knowledge`→`rag-mcp`、`/mcp/web`→`pw-mcp-gated`（不接原始 playwright）；後端各一個常駐 stdio session；每個 CLI 一把 Bearer token（辨識 client、寫稽核）；稽核：`/mnt/c/ai_projects/agent_audit/gateway_YYYYMMDD.jsonl`（ts、client、group、tool、**args_sha256**、duration_ms、ok；不存參數原文）。
- token：`~/.config/mcp-gateway/env`（600）＋每個 CLI 的 `env.<cli>`（600），**不進備份也不進 git**；設定檔只放 `${MCP_GW_TOKEN_…}` 參照。
- `mcp-gateway.service`（systemd --user，`RequiresMountsFor=/mnt/c`，埠 8770 事先確認未佔用）已 enable 並運作。
- 修過一個問題：`rag_search` 經閘道失敗（`worker exited rc=1`）——MCP stdio 預設只傳精簡環境，`rag-mcp` 用 `systemd-run --user --scope` 起查詢 worker 需要 `XDG_RUNTIME_DIR`／`DBUS_SESSION_BUS_ADDRESS`；閘道改成明確傳這兩個。`rag-mcp` 本身與其 gpu-lease 行為沒改。
- kwin-mcp 與 Hermes gateway 沒動。

## 4. 接線
| CLI | 結果 | 寫法 |
|---|---|---|
| opencode | **已接** | `type: remote`＋`headers.Authorization: Bearer {env:MCP_GW_TOKEN_OPENCODE}`；`opencode-server.service` 加 `EnvironmentFile=env.opencode` 並重啟 |
| pi-local | 已接 | `mcp.json` `url`＋`headers`（`${VAR}`）；wrapper 載入 env.pi_local |
| omp-local | 已接 | 新增 `<agentDir>/mcp.json`，`type: http`；wrapper 載入 env.omp_local |
| claude-local | 已接 | `--mcp-config` JSON `type: http`＋headers `${VAR}`；wrapper 載入 env.claude_local |
| **hermes-local** | **跳過，維持原設定** | 它不是獨立行程：hermes-local 經由常駐的 Hermes gateway 行程（pid 29727，兩個 profile 共用）載入 MCP，變數 `${MCP_GW_TOKEN_HERMES_LOCAL}` 在該行程環境不存在，log：`not set in this profile's .env or secret source`；要讓它生效得改動／重啟 gateway 行程，違反「不動 hermes-gateway」，所以記錄並還原（`ailocal` 的 config 與 wrapper 都已還原，預設 `~/.hermes/config.yaml` sha256 前後一致 `c5680b88…`）。 |
kwin 設定原樣保留；所有改動前備份在 `backup/`。

## 5. 實測（真實呼叫；詳見 `runs/`、`gateway_audit_sample.jsonl`）
| CLI | knowledge（H3 對白 QC 規則） | web（example.com 標題） | 稽核 log |
|---|---|---|---|
| opencode | 正確（CER≤0.15 PASS／≤0.40 WARN／其餘 FAIL 自動 reroll；47 s） | Example Domain（39 s） | rag_search、browser_navigate ✔ |
| pi-local | 正確（51 s） | Example Domain（19 s） | rag_search×2、rag_keyword×4、browser_* ✔ |
| omp-local | 正確（70 s） | Example Domain（8 s） | rag_search、rag_get、browser_navigate ✔ |
| claude-local | 正確（59 s） | Example Domain（50 s） | rag_search、browser_navigate ✔ |
| hermes-local | 未接線，不算 | — | — |
（第一輪 `rag_search` 因上述環境問題失敗，各 CLI 以 `rag_keyword` 備援仍答對；修好後重跑，`rag_search` 全部 ok。）
**token 前後**（模型模板實測）：
| CLI | 接線前 | 接線後 |
|---|---|---|
| opencode／pi-local／claude-local | 14830（kwin＋web） | 15545（＋knowledge 916） |
| omp-local | 0 | 5634（knowledge＋web） |
| hermes-local | 14830 | 14830（未變） |
閘道骨架本身沒有降低注入量，只是統一入口並加了 knowledge；減量要靠之後的分組／按需載入。
**並行**：同時 3 個查詢（`rag_search`、`rag_keyword`、`browser_navigate`）連跑兩輪都成功，首輪 6.4 s（含 worker 冷啟動）、第二輪 0.5 s，閘道與 rag-mcp 沒卡死、互不干擾。

**opencode client 卡住（已找到根因）**：`opencode run --attach` 在 non-TTY 時會等 stdin，造成偶發卡住（不建立 session）；與閘道無關。`b1_driver.py` 與 `code-run` 對所有 CLI 都改成 `stdin=DEVNULL`（`code-run` 改前備份 `backup/code-run.before_b1`）。另：這個版本的 `opencode run --format json` 輸出沒有最終 text 事件，答案是從 server 的 session 讀取。

## 6. 回歸（code-run，rt_repo，T2，各一次）
omp-local 89 s、pi-local 98 s、opencode 83 s、hermes-local 90 s、claude-local 89 s：**5/5 PASS**，每筆回歸 passed=3，`outside_writes` 空（閘道 log 目錄在 `agent_audit/`，不在守衛範圍內，沒有誤判，不需要調整守衛）。opencode、pi 另有新增測試（agent_tests 4／6，僅記錄）。

## 已知限制／待決定
1. Bearer token 只用來辨識 client 與寫稽核，**擋不住同一使用者下的 agent**（hermes-local 的 agent 就曾從閘道行程環境取得 token）；閘道只綁 127.0.0.1。
2. hermes-local 未接線；要接需決定是否讓 Hermes gateway 行程取得 token（例如在其環境檔加變數並重啟），這需要你決定。
3. `web` 後端是單一共享的瀏覽器 session，五套 CLI 共用同一個頁面狀態；pw gate 以 client `gateway` 執行，需要 Owner 確認的動作（W2）在閘道下一律拒絕。
4. 垃圾桶內 3 個鏡像沒有的項目請你確認是否要保留。


---
**B1 結案**（2026-12-09）：B1 的未竟事項（按任務載入、web 唯讀組、瀏覽器隔離、hermes-local 接線）已在 `b1b_report.md` 完成；其中「hermes-local 被共用 Discord gateway 擋住」的判斷已更正（實為 ailocal 自己的獨立 gateway）。
