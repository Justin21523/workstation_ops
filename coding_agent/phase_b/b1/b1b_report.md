# Phase B1b 報告：按任務載入工具、web 唯讀組、瀏覽器隔離、hermes-local 接線

日期：2026-12-09。結論：五項都完成；`code-run`（coding profile）五套 CLI 全 PASS（passed=3）。
本輪更正了 B1 報告的一個錯誤判斷（見「步驟 4」）。

## 步驟 0：垃圾桶 3 項保全
- 用 `cp -an` 複製到 `/mnt/backup6tb/downloads_mirror/`，沒有移動、沒有清垃圾桶。
- 兩份 `.docx` 的 sha256 與垃圾桶原檔一致（`8094e84dfce61740…`、`8e6e8780b7bca752…`）；`h3_3c2_stage2a_review_20261206_043605/` 7 個檔逐檔 sha256 一致。

## 步驟 1：Profile（按任務載入）
`MCP_PROFILE=coding|interactive|desktop`；各 CLI 預設 interactive，`code-run` 預設 coding，可用 `code-run --profile desktop` 改。全域設定都沒改，只動下列檔（改前已備份 `backup/*.before_b1b`）。

| CLI | 切換方式 | 結果 |
|---|---|---|
| claude-local | wrapper 依 profile 選 `--strict-mcp-config --mcp-config profiles/claude-local.<p>.json` | 可切 |
| omp-local | `--only-mcp knowledge[,web-read[,kwin]]`（omp 原生旗標）；`mcp.json` 新增 `web-read`、`kwin` 兩個條目 | 可切 |
| pi-local | `PI_CODING_AGENT_DIR` 指到 `agent-state/pi-local/<profile>/`（自己的 `mcp.json`，其餘檔以 symlink 連回 `~/.pi/agent`）；`pi mcp list` 驗證三組各自只連對應 server | 可切 |
| opencode | `opencode.json` 新增 `web-read` MCP 與 3 個 agent（`permission` deny 對應工具群組），`opencode run --attach --agent <profile>`；`default_agent=interactive` | 可切；**新增 agent 定義需重啟一次 opencode-server**（已做），之後切換不必重啟 |
| hermes-local | wrapper 依 profile 帶 `-t <toolsets>`（MCP server 名稱可當 toolset）；呼叫端自帶 `-t` 時以呼叫端為準 | 可切 |

五套都做得到，沒有需要「維持現狀」的 CLI。

## 步驟 2：`/mcp/web-read`
- 後端同為 `pw-mcp-gated`，只公開 8 個工具：`browser_navigate`、`browser_navigate_back`、`browser_snapshot`、`browser_take_screenshot`、`browser_find`、`browser_wait_for`、`browser_tabs`、`browser_close`。列表過濾＋呼叫端攔截（回「tool not available in group web-read」）並寫稽核（`denied: not in read-only set`）。
- 實測（唯讀 client）：`browser_evaluate`、`browser_click`、`browser_type`、`browser_file_upload`、`browser_run_code_unsafe` 全被拒。
- `/mcp/web` 維持完整版：會改變頁面的 `browser_evaluate` 仍被 W2 擋下（無 tty → 不執行），唯讀的 `document.title` 可執行。
- 注意：**沒有任何 profile 載入完整 `/mcp/web`**；要用需自行在該 CLI 設定加回。

## 步驟 3：瀏覽器隔離
- 實測：兩個不同 token（probe、opencode）同時開 `example.com` 與 `example.org`（每輪對調），各自導覽後等 1 秒再讀 `browser_tabs` URL，並再 snapshot。3 輪全部只看到自己的 URL，無串頁（`isolation_result.json`）。
- **最後的隔離方式：每個 client（Bearer token）在每個後端各一個獨立的 `pw-mcp-gated`／Chromium 實例**（`--client gw-<name>`，懶啟動，同一 client 的 `web` 與 `web-read` 共用自己的那個）。`ps` 可見兩個獨立行程。
- 誠實說明：這個隔離設計在第一次測試時就已經是最終版（我在修下面那個後端死亡問題時一併做了），所以**沒有**先在共用實例上重現串頁再修。
- 順帶修掉一個 B1 遺留問題：`pw-mcp-gated` 內部 `agent-run --timeout 3600`，一小時後後端會死，原本共用的常駐 client 不會重連，`/mcp/web` 會回空清單。現在後端懶啟動、keep_alive；實測 kill 掉某 client 的後端後，下一次呼叫自動重生。
- 副作用：各 client 的 Chromium 會一直活到 gateway 重啟（尚未做閒置回收）。

## 步驟 4：hermes-local 接線
**更正：B1 的判斷是錯的。** 擋住 hermes-local 的不是 Discord 用的常駐 gateway，而是 `ailocal` profile 自己的獨立 gateway（pid 29727，`HERMES_HOME=profiles/ailocal`，`gateway.standalone: true`，`platforms: {}`，`--idle-exit`），它啟動時沒有 token 環境。Discord gateway 是 `hermes-gateway.service`（pid 3565，default profile）。
所以**沒有改也沒有重啟 Discord gateway**：
- 備份（chmod 600，目錄 700）：`~/.hermes/backup_b1b_secrets/`（default `.env`、`config.yaml`、`hermes-gateway.service`、ailocal 的 `.env`／`config.yaml`、wrapper）。報告不含內容。
- 未修改 default 的 `.env`、`config.yaml`、服務檔；sha256 前後一致（`config.yaml` 開頭 `c5680b88b743`、`.env` 開頭 `eccb38811dbf`、service 開頭 `097d7b7caba1`）。
- 只動 ailocal：`config.yaml` 的 `mcp_servers` 改為 `knowledge`、`web-read`（經閘道，`${MCP_GW_TOKEN_HERMES_LOCAL}`）、`kwin`（原本的直連）；新增 `~/.config/mcp-gateway/env.hermes_local`（600）；wrapper 載入該檔。
- 重啟：確認 `active_agents=0`、無 Discord 平台後，只對 pid 29727 送 SIGTERM；下一次 `hermes-local` 會以含 token 的環境重新拉起。（未使用 `hermes gateway stop`，因為它可能停到 systemd 的 Discord 服務。）
- 檢查：`hermes-gateway.service` active、MainPID 3565 未變、NRestarts=0、啟動於 12-08 22:21（沒有重啟）；重啟前後 journal 無錯誤；default profile `hermes mcp list` 的 pw／kwin／rag 仍為 enabled。沒有在 Discord 發任何訊息。
- hermes-local 經閘道答題：knowledge（`rag_search`，答對 h3-dialogue-qc／`h3_1_report.md`）與 web-read（`browser_navigate` → Example Domain）各一題；閘道稽核 log 有 client=`hermes-local` 的 `knowledge`／`web-read` 紀錄（真實 MCP 呼叫，不是 JSON-RPC 旁路）。
- 風險／提醒：ailocal 獨立 gateway 的環境在啟動時就固定；日後輪替 hermes-local token 要重新結束該 gateway 行程。

## 步驟 5(a)：工具說明 token
方法沿用 B1（本機模型 `usage.prompt_tokens` 有 tools 減沒有，OpenAI tools 格式；`tool_tokens_profiles.json`）：

| Profile | 工具 | token |
|---|---|---|
| coding | knowledge（4） | 916 |
| interactive | knowledge＋web-read（4＋8） | 2,377 |
| desktop | ＋kwin（4＋8＋37） | 12,288 |
| B1 的全載入（對照） | knowledge＋web 完整（25）＋kwin | 15,545 |

各 CLI 實際送給模型的第一個請求（量測代理 8090，任務「Reply with just: OK」；`prompt_tokens` 含各 CLI 自己的系統提示與內建工具，所以只看 profile 之間的差）：

| CLI | coding | interactive | desktop | 備註 |
|---|---|---|---|---|
| opencode | 9,588 | 11,057 | 21,267 | 對照：B1 的全載入（build agent）25,985 → coding 降 63%。用臨時第二個 server（4097，只改 baseURL）量，已關閉 |
| omp-local | 11,031 | 11,395 | 12,779 | MCP 工具確實逐個注入 |
| hermes-local | 10,113 | 12,768 | 13,682 | desktop＝先前預設（13,682） |
| claude-local | 12,819 | 12,897 | 13,251 | MCP 工具說明為延後載入，tools 區塊字元數三者相同；差異只在提示中的 server 清單 |
| pi-local | 3,336 | 3,359 | 3,390 | pi 用 codemode，MCP 工具不逐個注入；B1 報告對 pi 的 15,545 是通用上界，不是 pi 實際值 |

## 步驟 5(b)：`code-run`（coding profile）對 `rt_repo` T2
五套全 PASS、passed=3、所有 gate 檢查通過（`b1b_regress_gate_summary.json`）。

| CLI | B1b 耗時 | B1 耗時 | 差 |
|---|---|---|---|
| omp-local | 116 s | 89 s | +27 |
| pi-local | 91 s | 98 s | −7 |
| opencode | 78 s | 83 s | −5 |
| hermes-local | 141 s | 90 s | +51 |
| claude-local | 88 s | 89 s | −1 |

每套只跑一次，耗時沒有可歸因的改善；omp 與 hermes 比 B1 慢，**原因未查**（hermes 這次是 ailocal gateway 重啟後的第一輪 coding profile，可能含冷啟動，但未驗證）。降 token 的效益在這個小任務上看不出時間差。

## 閘道並行
3 個查詢同時（`rag_search`、`rag_keyword`、`web-read browser_navigate`）連跑兩輪都成功：首輪 10.5 s（含 rag worker 冷啟動），第二輪 0.5 s。

## 仍開著的事項
- Downloads 刪檔的操作者仍未查明（B1 結論不變）；垃圾桶 3 項已有鏡像備份，可由你決定是否清垃圾桶。
- Bearer token 只識別 client 與寫稽核，擋不住同使用者的 agent（B1 結論不變）。
- 完整 `/mcp/web`（含 W2）目前沒有 profile 載入；`kwin` 仍是各 CLI 直連，沒經閘道。
- Chromium 實例未做閒置回收；ailocal gateway 的 token 環境固定在啟動時。
- 本輪沒做的：驗證各 CLI 在 interactive／desktop profile 下的真實任務表現（只驗證了連線、工具數與 token；hermes-local 另有 knowledge／web-read 實答）。

## 檔案
`b1b_report.md`、`result_b1b.json`、`tool_tokens_profiles.py/.json`、`gw_isolation.py`、`isolation_result.json`、`b1b_regress.sh`、`b1b_regress_*.out`、`b1b_regress_summary.txt`、`b1b_regress_gate_summary.json`、`b1b_concurrent.json`、`tools_snapshot_b1b/`（gateway.py、profiles、wrapper、設定片段；不含 token）、`backup/*.before_b1b`。
