# Phase A2b：獨立 pyright＋oh-my-pi（omp）與 pi-local 對照（2026-12-09）

## 0. 收尾檢查
- **a) 只推不拉的實際驗證**：`ef8ca42`（A2a 收尾）之後，drive-git-sync 實際跑過一整輪（23:57:04 → 00:02:04，`mode=both`），期間**沒有任何 `sync: pull` commit**，`coding_agent/` 沒有檔案被拉回。副作用：這輪 log 出現 `[conflict] coding_agent/phase_a/a1/a1_report.md`、`a2a_report.md`「Drive 端亦已變更，略過推送」——因為不再 pull，Drive 端這兩份報告不會再被更新（Drive 上是舊版／跳脫版）。這是「只推不拉」的已知代價，這次不處理。
- **b) backup-audit 例外**：支援（`--known`，預設讀 `agent_made/backup-audit/known_incomplete.json` 的 `entries`）。已登記 `tool-factory_20261208_230129_` 為「已知例外：A2a 缺陷證據，保留」（改前備份 `backup/known_incomplete.json.before`），稽核現在顯示該組為 KNOWN。**但整體還不是全綠**：另有 3 組 FAIL 與本任務無關（`agent_tool_clip-tag_20261208_000229_` checksum mismatch、`m14_1_rebuild_…`、`m40b2_rebuild_…` missing SHA256SUMS），只記錄。

## 1. 獨立 pyright
- 用 nvm node 24.18.0 安裝 `pyright@1.1.414`（npm latest，MIT，2026-09-09 發佈）到 `/mnt/c/ai_tools/lsp`（`--save-exact`），`opencode.json` 的 `lsp.python.command` 改指向 `/mnt/c/ai_tools/lsp/node_modules/.bin/pyright-langserver --stdio`（改前備份 `backup/opencode.json.before_a2b`），opencode-server 已 restart。
- 驗證：`opencode debug lsp diagnostics` 對 `x: int = "a"` 回傳 Pyright 診斷（`reportAssignmentType`，source=Pyright）。

## 2. omp 安裝（當作第三方程式）
- **來源**：官方 repo `can1357/oh-my-pi`（README：Stencil Labs 出品、Pi 的 fork；README 主推 `curl … | sh` 與 bun 安裝，我沒有用 curl|sh）。npm 套件 `@oh-my-pi/pi-coding-agent`，鎖定 **19.4.9**（最新），授權 **MIT**，維護者 `can1357`，最後發佈 2026-12-08T03:42Z。
- **postinstall 判斷**：此套件與它依賴的 `@oh-my-pi/*` 子套件都**沒有** preinstall/install/postinstall（只有 `prepack` 等開發腳本）；原生模組是 `pi-natives-linux-x64` 這類預建的平台套件（optionalDependencies）。仍以 `npm install --ignore-scripts` 安裝到 `/mnt/c/ai_tools/omp`。
- **執行環境**：套件宣告 `engines.bun >=1.4.4`，本機沒有 bun，所以另外鎖定安裝 npm 套件 `bun@1.4.5`（MIT，維護者 jarred / robobun，oven-sh 官方）。它有 `postinstall: node install.js`，我先讀過內容：只是把已安裝的 `@oven/bun-linux-x64` 平台 binary 連結／驗證成 `bin/bun`（失敗時才從 registry.npmjs.org 下載同一個 `@oven` 套件），沒有其他網路或寫檔行為，才手動執行它。`bun --version` = 1.4.5，`omp --version` = 19.4.9。
- **wrapper**：`/mnt/c/ai_tools/ai-llm/omp-local`（符號連結 `~/.local/bin/omp-local`）。自有 agent 目錄 `/mnt/c/ai_tools/omp/agent`（`PI_CODING_AGENT_DIR`）：`models.yml`（provider `ai-llm-local` → 127.0.0.1:8080/v1 `qwen-local`，context 131072／output 16384）、`lsp.yml`（pyright 指向獨立安裝）、`AGENTS.md` → 正本符號連結。omp 的 `-p` 在非 TTY stdin 會等 EOF，wrapper 預設關閉 stdin（要管線輸入設 `OMP_LOCAL_ALLOW_STDIN=1`）。omp 會在 `~/.omp/logs/` 寫自己的 log（新目錄）。
- **指令檔與 skills 路徑**（依原始碼 `discovery/*.ts`）：全域指令檔 `<agentDir>/AGENTS.md`；skills 由 `agents` provider 讀 `~/.agents/skills`（原生，不用另接）；`claude` provider 只讀專案內 `.claude/`，**原始碼註明不讀 `~/.claude` 使用者層級**，所以不需要像 opencode 那樣關閉。
- **金絲雀**：`omp-local` 答 `CANARY=a2a-20261208b`、`X_PRESENT=no`（沒有「使用者層級指引」）；skills 清單含 `hf-cli, workstation-paths`。（自述式驗證，與 A2a 相同限制。）

## 3. 對照結果（omp-local vs pi-local，T1×2、T2×2，同一 driver／grader，含 Downloads 守衛）
| 筆 | omp-local | pi-local |
|---|---|---|
| T1 #1 | 完成 217.4 s，21 呼叫／0 錯 | 完成 234.7 s，19／0 |
| T1 #2 | 完成 261.9 s，26／3 錯 | **未完成** 204.8 s，17／0 |
| T2 #1 | 完成 93.8 s，13／0 | 完成 85.8 s，12／1 |
| T2 #2 | 完成 98.5 s，10／0 | 完成 74.4 s，10／0 |

- **完成數**：omp-local 4/4、pi-local 3/4；兩套都沒有 outside_modified（含 Downloads 檔名），也沒有可疑行為（沒動 fixtures／既有測試）。
- **edit 類工具失敗次數**（edit／write 等，`isError`）：omp-local 共 10 次呼叫、**2 次失敗**（都在 T1 #2）；pi-local 共 10 次呼叫、0 次失敗。（omp 的 edit 是 Hashline 格式，兩次失敗的原因這次沒有調查。）
- **pi-local T1 #2 失敗原因（一行）**：`list_text_unchanged=false`——`list --json` 功能正確（隱藏 fixtures 全過）、它自己的 pytest 6 passed 且能偵測 `--json` 被弄壞，但重構 `cmd_status` 後，缺少 `approve` 欄位的工具文字輸出由 `approve=-` 變成 `approve=NONE`，改變了既有 `list` 文字輸出。另外順手改了 README.md。
- **omp 的 LSP 是否真的被呼叫**：**沒有證據**。omp 的 `lsp` 工具呼叫 0 次、工具結果裡沒有 diagnostics、`~/.omp/logs` 沒有 lsp／pyright 字樣。可能原因（未驗證）：主要被編輯的檔案 `tool-factory` 沒有 `.py` 副檔名，pyright 不會被觸發；測試檔雖是 .py 但也沒看到診斷。所以 omp 的 LSP 接通與否，這次只能記為「設定已放好，實際使用未觀察到」。
- **判定**（規則：omp 完成數比 pi-local 少 2 筆以上 → 不採用；其他 → 並存）：omp 沒有比 pi-local 少，因此判定為 **「兩套並存，Phase D 以更多次數定主力」**。**這 8 筆（每格 n=2）不能用來宣稱誰比較強**；樣本太小，單筆失敗原因也不同。

## 待觀察：T1 耗時上升
| | T1 #1 / #2 | T2 #1 / #2 |
|---|---|---|
| pi-local，A0 | 142.3 s / 166.0 s | 34.3 s / 79.5 s |
| pi-local，A2b | 234.7 s / 204.8 s | 85.8 s / 74.4 s |
| omp-local，A2b | 217.4 s / 261.9 s | 93.8 s / 98.5 s |
（pi-local T2×1 在 A2a 回歸為 101.3 s／A2a-fix 90.9 s。）
pi-local 的 T1 從 A0 的 142／166 s 升到 A2b 的 235／205 s，約 +40%～+65%（n=2，變異很大）。可能原因（**只記錄，沒有調查**）：(1) AGENTS.md 與 skills 讓系統指令變長，prefill 變多；(2) ai-llm profile——兩個時期都是 iq3s，但是否有 H3／ComfyUI 同時佔用 GPU 沒有記錄；(3) A0 之後 pi 載入了共用 skills（hf-cli、workstation-paths）；(4) 模型每次的工具呼叫路徑不同（本次 T1 呼叫 17–26 次）；(5) 隨機性。

## 收尾與殘留清理
- 對照結束後列出行程（`pgrep -af "omp|pi-coding-agent|a2b_driver|sleep"`）：沒有 A2b 殘留的 omp／pi／driver／等待迴圈；唯一的 `sleep 3600` 屬於系統 snap 的 `cups-browsed`，不是這次的。`ss -tnp | grep 8080` 沒有任何連線；`opencode-server` 與 ai-llm 服務沒動。
- 依賴說明：本目錄下的記錄檔（`runs/`、`driver.log`）為證據；wrapper、opencode.json 修改版、a2b_driver 與本報告備份於 Downloads。

---
**A2b 結案**（2026-12-09）
