# M13-1 驗收報告：Hermes Agent 受信任核心落地並連通本機 LLM（2026-12-01）

## 結論

**verified：T1～T3 實測通過**，前提是套用你在對話中選定的「留 v0.23.5 並隔離」。 新版 Hermes 每次呼叫都要經過本機 gateway 程序；隔離前 T1 失敗，`hermes-local` 依程式碼推定同樣無法使用。

## 1\. 版本

|  | 升級前 | 升級後 |
| :---- | :---- | :---- |
| 版本 | v0.13.0 (2026.5.7) | v0.23.5 (2026.9.24)，stable |
| commit | `5d90386baab5` | `a428f5344f77` |
| Python | 3.11.15 | 3.14.9 |
| 安裝路徑 | `~/.hermes/hermes-agent` | 同左 |
| `~/.local/bin/hermes` 指向 | `venv/bin/hermes` | `.hermes/bin/hermes` |
| `~/.hermes` 大小 | 2.9G | 6.7G |

- 安裝腳本：官方 `install.sh`（sha256 `c73dad4dcf7c9ecadb98578e28cc763d23d7be3fa1b513545319038795493214`），先下載、閱讀後執行。  
- 參數 `--skip-setup --skip-browser --skip-computer-use --verbose`，並用 `setpriv --no-new-privs` 禁止提權；回傳 0。未出現 OpenClaw 遷移提示。

### Issue NousResearch/hermes-agent \#73739

`tool_search.enabled: false` 時 MCP 工具消失。查詢結果：**OPEN**（最後更新 2026-07-30）；修正 PR \#73818 **OPEN 未合併**（commit `7284701f` 不在 v0.23.5）。本機設 `tools.tool_search.enabled: true`（該 issue 列出的繞法）。本機沒有嘗試重現。

## 2\. B 步驟：前置量測（升級前）

- `ai-llm status`：iq3s（`ai-llm-iq3s.service`）；model id `qwen-local`（實查），n\_ctx 262144。  
- MemAvailable 45311740 kB（寫入基準檔時）。  
- system：`r9700-production-profile`、`h3-studio` active；`qwen-local-llm` inactive（unit 不存在）。  
- user：`ai-llm-iq3s`、`ai-comfyui`、`gpu-monitor-guard.timer` active。  
- 既有 Hermes：`hermes`、`hermes-local`、26 個 profile（含 `ailocal`，MCP：`kwin`、`web`）；default profile 註冊 13 個指向 `~/.openclaw/mcp-servers/` 的 MCP。  
- **`~/.openclaw` 存在**（與預期不符）。只記錄，未修改；前後 `find` 比對 0 差異。  
- 完整輸出：`evidence/B_before.txt`、`evidence/B_hermes_before.txt`。

## 3\. 實際設定（`~/.hermes/config.yaml`，權限 600；`~/.hermes` 700）

以 `hermes config set/unset` 寫入，key 名稱出自該版文件與 `config_defaults.py`：

| key | 值 |
| :---- | :---- |
| `model.provider` | `custom` |
| `model.base_url` | `http://127.0.0.1:8080/v1` |
| `model.default` | `qwen-local` |
| `model.api_key` | 移除（未填任何雲端 key） |
| `model.context_length` | 131072（沿用舊值；伺服器為 262144） |
| `tools.tool_search.enabled` | `true` |
| `tools.connectors.enabled` | `false`（雲端 connectors） |
| `telemetry.shared_metrics.enabled` / `send` | `false` / `false` |

`monitoring.export.otlp.enabled`、`monitoring.gateway_health_export.enabled`、`fallback_providers` 原本就是關閉／空。

### 隔離措施（可逆）

| 項目 | 內容 |
| :---- | :---- |
| 舊 `hermes-gateway.service` | 移出 `~/.config/systemd/user/`（原本就 disabled、inactive） |
| 排程 | default profile 18 個啟用中的 cron job 改為 paused |
| Discord | 26 個 `.env` 的 `DISCORD_*` 行加註解 |
| openclaw MCP | default profile 13 個設 `enabled: false` |
| 啟動前檢查 | 26 個 profile 的啟用平台皆為空（`evidence/preflight_platforms.log`） |

- 備份：`~/.hermes.m13_1_isolation_20261201_152748/`（700，含 token，不進 Downloads）。  
- 還原：`bash /mnt/c/ai_projects/workstation_ops/m13/restore_isolation.sh`。**此腳本只做過語法檢查，沒有實際執行過。** 還原後 Hermes 指令會再次被舊 unit 擋下。

### 升級自動做的變更

- 26 份 profile 設定與 default 設定轉為 `_config_version: 54`；`ailocal` 只有縮排與版本欄位不同。  
- 內建 skills 同步：`SKILL.md` 110 → 124（新增 15、`dogfood/SKILL.md` 消失）。  
- **你原本的本機修改被 `git stash`**（`stash@{0}`，16 個檔案，含 Discord bot-to-bot 修改），目前不生效。diff 另存 `evidence/hermes_local_patches.diff`（僅追蹤中的檔案）。  
- `~/.bashrc`、`~/.profile` 未變。

## 4\. T1：單次問答

指令：`hermes -z "用一句繁體中文說明你現在連的是哪個本機模型" -t terminal --usage-file ...` （`-t terminal` 限定工具集。）

**第 1 次（隔離前）：失敗**，回傳 1，1.01 s：

```
Error: Gateway inaccessible: service_identity_unverified (the command runs 'gateway run --replace', not gateway run)
```

（原始檔被重跑覆寫，此段抄自當時輸出。）

**第 2 次（隔離後）：通過**

```
我現在連接的是本機 llama-server（127.0.0.1:8080）上運行的 `qwen-local` 模型，支援文字與圖片輸入，上下文視窗 262,144 tokens。
```

- 耗時 80.73 s；其中 gateway 冷啟動約 53 s，模型回合約 27 s。  
- 8080 回報：60.5 tok/s（107 tokens）、53.3 tok/s（55 tokens）。  
- 模型實際呼叫一次 `terminal`（curl `/props`、`/v1/models`）。  
- **回覆有一處錯誤**：後端不是 `llama-server`，是 strata 引擎。model id、port、上下文長度正確。

## 5\. T2：真實工具呼叫

要求執行 `ai-llm status` 並讀 `CURRENT_STATE.md` 第一個標題，回覆須逐字照抄。

**第 1 次即通過**，未做任何格式修正，未切換 `ai-llm fast`。

- 工具呼叫紀錄：`terminal: ai-llm status`、`terminal: grep -m1 -E '^#{1,6} ' .../CURRENT_STATE.md`  
- 回覆的程式碼區塊與直接執行結果 **35 行逐位元組相同**（執行前、後兩次直接輸出也相同）。  
- 標題相同：`# 工作站現況（2026-12-01 3D 第一階段結案）`  
- 耗時 9.28 s；80.8 tok/s（82 tokens）、65.6 tok/s（310 tokens）。  
- 原始檔：`runs/T2.stdout.txt`、`runs/T2.direct_before.txt`、`runs/T2.compare.json`、`runs/T2.session.jsonl`。

## 6\. T3：影響檢查

| 項目 | 結果 |
| :---- | :---- |
| 5 個服務的 `ActiveEnterTimestamp`／PID／NRestarts | 前後完全相同 |
| `ai-llm` | 仍為 iq3s |
| `systemctl --failed`（system、user） | 0、0 |
| `hermes-local -z`（`-t terminal`） | 回傳 0，回覆「正常」，5.40 s，55.9 tok/s |
| `hermes-local -z`（預設工具集） | 回傳 0，回覆「正常」，22.92 s，40.0 tok/s |
| `ailocal` MCP | `web` 25 個、`kwin` 41 個工具註冊成功（只驗證註冊，未呼叫） |
| 訊息平台／今天執行的排程 | 0／0 |
| Hermes 監聽 port | 執行期間 `127.0.0.1:45097`（gateway，本機用戶端連線用，埠號隨機）；結束後 0 |
| gateway 閒置結束 | 15:53:35 自行結束（閒置 600 s） |
| 其他新 port | `127.0.0.1:6463` 是你的 Discord 桌面程式（15:29:32 啟動），非 Hermes |

## 7\. RAM／RSS

| 狀態 | 數值（KiB） |
| :---- | :---- |
| 執行中：用戶端（gateway 已在跑） | 峰值 75080（T2）～193740（hermes-local） |
| 執行中：gateway 程序樹 | 峰值 785632（T1） |
| 閒置等待中：gateway 程序樹／主程序 | 約 753740／494948 |
| 閒置逾時後 | 0（無 Hermes 程序） |
| MemAvailable：基準 → gateway 在跑 → 結束後 | 45311740 → 44670676 → 44880340 |
| SwapFree：同上三點 | 5905776 → 5780564 → 3586668 |

SwapFree 在最後一次量測下降約 2.2 GiB，原因未判定。事後查看 swap 佔用最高的是 `ai-comfyui`（約 2.7 GiB）與瀏覽器；沒有 Hermes 程序，kernel log 無 OOM。

## 8\. 已知限制

1. 新版沒有「不經 gateway」的模式。用完後 gateway 會常駐 10 分鐘（約 0.75 GiB），不是 service。  
2. gateway 啟動時會載入所有 profile 的 MCP，包含 `ailocal` 的 `kwin`（桌面控制）與 `web`；`web` 透過既有的 `agent-run` 沙盒啟動（內含 `sudo -n agent-exec`）。  
3. **`-z` 模式自動略過核准提示**，Hermes 以 justin 身分執行，而本機有 NOPASSWD sudo。受信任核心的權限控管要在 M13-4 處理。  
4. 冷啟動慢（約 53 s）。  
5. M13-2 開 Discord 前要處理：`DISCORD_*` 只解開需要的那一份；本機 bot-to-bot 修改在 stash；`platform_toolsets.discord` 的 `hermes-discord-minimal` 在新版不存在。  
6. 舊的 18 個排程維持暫停；是否保留由你決定。  
7. `hermes-webui.service`（disabled）仍指向舊環境，未測試。  
8. `model.max_tokens`、舊的 `providers.local-ollama` 區塊仍在設定檔；新版文件說前者不再讀取。  
9. `--skip-browser`：Hermes 內建瀏覽器工具未安裝（`hermes pm install chromium` 可補）。

## 9\. 備份

| 內容 | 位置 |
| :---- | :---- |
| 升級前完整 `~/.hermes` | `~/.hermes.pre_m13_1_20261201_152748/`（700） |
| 隔離前檔案 | `~/.hermes.m13_1_isolation_20261201_152748/`（700） |

## H3 對接點

狀態：**planned**（本里程碑沒有連 H3、沒有改 h3 程式碼或資料庫）。

- M13-3：做 `h3-studio` **唯讀** skill（經既有本機 API `127.0.0.1:8000` 查詢專案、episode、clip 狀態）；不寫資料庫。  
- 稽核 JSONL 預留欄位：`project`、`episode_id`、`clip_id`（無對應時為 `null`）。