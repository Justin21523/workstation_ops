# M17 Local Agent 全能化底座結案總報告（M17 Closure Report）

- **結案日期**：2026-12-12
- **Phase D 總回歸基準**：`8cd970d`（結案提交見 git log 最新 commit）
- **雙卡配置與健康快檢**：
  - 推理側（AMD R9700 32GB）：`strata_iq3s.json` 於 `127.0.0.1:8080`，`ai-llm-sidecar` 於 `127.0.0.1:8082`（`/v1`）與 `127.0.0.1:8083`（Trace 觀察頁），全數僅綁 loopback。
  - 創作側（NVIDIA RTX 5080 16GB）：`gpu-lease` 就緒無殘留租約，VRAM 歸位基線 `283 MiB`（`encoder.stats: 0, 0`），`ai-comfyui` 就緒於 `127.0.0.1:8188`。
  - 桌面與服務：`MemAvailable 40.74 GiB`、`ThemeGuard` 7/7 SHA256 全不變、`fcitx5` PID `5875` 存活、實體桌面視窗 `9 → 9`、`systemd` system/user failed 皆 `0`、8 條紅線違規 **`0`**。

---

## 一、M17 全里程碑交付總表

| 階段 | 對應 commit | 核心成果摘要 | 見證單路徑 | 6TB 鏡像路徑 |
|---|---|---|---|---|
| **D1** | `87705ce` | `:8082` `ai-llm-sidecar` 推理線材正規化上線（reasoning 雙欄位、`tools`/`<think>` 清洗），5 套 CLI 改接，回歸 12/12 過 | `coding_agent/m17/d1/witness_d1.md` | `/mnt/backup6tb/m17_witness_d1_20261211/` (`11/11 OK`) |
| **D2 (P2-0)** | `c2e4a11` / `ed2b5f4` | 1.7x Breeze Dark 沙盒桌面外觀繼承（`ThemeGuard`）、`coordmap.py` 單一座標換算、AMD iGPU `renderD129` fMP4 錄影架構 | `coding_agent/m17/d2/witness_d2.md` | `/mnt/backup6tb/m17_witness_d2_20261211_224543/` (`16/16 OK`) |
| **D4 (P1-0/1)** | `4921e0f` | CLI 壓測篩選（`pi-local 1.5.2` 勝出）、`AGENTS.md` 單一正本、`ai` 統一入口＋8 共用指令、OpenClaw audit critical 1→0 | `coding_agent/m17/d4/witness_d4.md` | `/mnt/backup6tb/m17_witness_d4_20261212_112224/` (`33/33 OK`) |
| **P1-2 / P1-3** | `05ca5aa` / `474f99e` / `e0b1ab9` | `:8083` Trace 記憶體 ring（50 session/64MB）＋`ai-witness`；`media_prepare` MCP＋`media-drop`＋`opencode-web` | `coding_agent/m17/p12/witness_p12.md` | `/mnt/backup6tb/m17_witness_p12_traces/` |
| **P1-4** | `bd7830d` | 獨立 `agw2` W2 daemon＋`/run/agent-guard/w2.sock`（`SO_PEERCRED`）、`real_gate` 升級、`kimaki` bwrap 沙盒實測 | `coding_agent/m17/p14/witness_p14.md` | `/mnt/backup6tb/m17_witness_p14_traces/` |
| **P1-5** | `c95344e` | `:8083` 預設展開＋per-agent lanes、`ai --trace-pane`、`ai-orchestrate`（併發≤2）、Web2D PASS／Godot3D 誠實 3-strike handoff | `coding_agent/m17/p15/witness_p15.md` | `/mnt/backup6tb/m17_witness_p15_20261212_203232/` (`25/25 OK`) |
| **P1-5b** | `87b7f70` | 清除 `BASH_FUNC_*` 假錯與改良 `tracebuf.py`、`:8083` Claude Code 級綠紅 Diff UI、`ai-orchestrate` `iq3s` 路由、3 套進階 Grader | `coding_agent/m17/p15b/witness_p15b.md` | `/mnt/backup6tb/m17_witness_p15b_20261212_211844/` (`1/1 OK`) |
| **P2-1** | `2280cda` | CPU `RapidOCR`（`CUDA_VISIBLE_DEVICES=""`）、20 靶點盲測 `Holo2-4B` **20/20**（628ms）勝出、四層 `gui_locate.py`、25s VRAM 100% 歸還 | `coding_agent/m17/p21/witness_p21.md` | `/mnt/backup6tb/m17_witness_p21_20261212_215006/` (`1/1 OK`) |
| **P2-2** | `33cb7ff` | `/mnt/c/ai_tools/app-adapters/` 10 大 App 覆蓋實戰（11 軟體 10 PASS／Unity 待 `.ulf` 授權）、補齊 C3 Brave 驗證、iGPU 錄影 | `coding_agent/m17/p22/witness_p22.md` | `/mnt/backup6tb/m17_witness_p22_20261212_223255/` (`2/2 OK`) |
| **P2-3** | `ccd1edd` | `/mnt/c/ai_tools/long-task/`＋`security-layers/`（五層防禦）、驗收 C 雙故障注入自癒 PASS、驗收 E IPI `ASR=0.0%`／急停 ≤7ms PASS | `coding_agent/m17/p23/witness_p23.md` | `/mnt/backup6tb/m17_witness_p23_20261212_225036/` (`2/2 OK`) |
| **P2-5** | `8cd970d` | `/mnt/c/ai_tools/remote-agent/` 遠端橋接層、英文 W2 授權卡、`run_p25_e2e.py` 三情境 PASS、`PHONE_DISPATCH_RUNBOOK.md` | `coding_agent/m17/p25/witness_p25.md` | `/mnt/backup6tb/m17_witness_p25_20261212_230501/` (`1/1 OK`) |
| **Phase D** | 本結案輪 | 7/7 總回歸 **`2.66s` 全過**、潔淨室暫存清除、13/13 含雜湊 6TB 鏡像 `sha256sum -c` 全數 `OK`、總結與交接完成 | 本報告與 `phase_d/witness_inventory.json` | 全數 15 個 `m17_witness_*` 目錄已核對 |

---

## 二、新建共用底座工具索引（`/mnt/c/ai_tools/`）

| 套件目錄 | 核心職責與模組 | 主要 CLI / 呼叫入口 |
|---|---|---|
| `/mnt/c/ai_tools/ai-launcher/` | 統一 Agent 啟動器、即時 Trace 窗格、工作樹編排（`max_concurrency=2`）、H3/gpu-lease 引擎切換 | `ai`、`ai-trace-pane`、`ai-orchestrate`、`ai-witness`、`ai-handoff`、`engine-switch` |
| `/mnt/c/ai_tools/gui-grounder/` | 四層桌面視覺定位路由器（L1 AT-SPI → L2 CPU RapidOCR → L3 短命 `Holo2-4B`＋25s 看門狗 → `iq3s` 回退），統一走 `coordmap.py` | `gui_locate.py`、`ocr_locate.py`、`grounder_worker.py`（獨立 `/mnt/c/ai_tools/gui-grounder/venv`） |
| `/mnt/c/ai_tools/app-adapters/` | 11 類軟體「原生 API 優先、GUI 視覺兜底」可重用 Adapter（含 `ThemeGuard` 與安全 Discord 分頁器） | `registry.json`、`base.py`、`{brave,dolphin,libreoffice,vscode,blender,godot,unity,threejs,comfyui,kdenlive}_adapter.py`、`discord_formatter.py` |
| `/mnt/c/ai_tools/long-task/` | 長任務狀態機與自癒核心（JSON+JSONL 帳本、ReTRAIL 失敗信念、crash resume、3 次熔斷、VeriCUA Commit-Boundary 唯讀查證） | `ledger.py`、`loop_breaker.py`、`verifier.py`（單測 `test_long_task.py`） |
| `/mnt/c/ai_tools/security-layers/` | 五層縱深安全疊加前 3 層程式庫（CaMeL 標籤＋`:8082` Q-LLM `tools=[]`、PerceptFence Luhn/Token 遮蔽、AM-Sentry 寫入/檢索雙閘門） | `camel_guard.py`、`percept_fence.py`、`am_sentry.py`（單測 `test_security_layers.py`） |
| `/mnt/c/ai_tools/remote-agent/` | 手機 Discord 遠端派工執行橋接（L3 敏感預檢＋英文 W2 授權卡＋`SO_PEERCRED` 驗活＋虛擬優先自癒執行＋安全分頁回報） | `/mnt/c/ai_tools/remote-agent/cli.py`（`health`、`preflight`、`build-card`）、`task_runner.py`、`test_remote_agent.py` |

---

## 三、Phase D 總回歸實測結果（`coding_agent/m17/phase_d/run_m17_regression.py`）

- **總結果**：**`7/7 PASS`**，總耗時 **`2.66s`**：
  1. `:8082/:8083` Sidecar `pytest`：`27 passed, 12 subtests passed in 0.05s`（`0.44s`）
  2. P2-1 `coordmap.py`＋`RapidOCR`（CPU）：`CUDA_VISIBLE_DEVICES=""`、`found=true`、`conf=0.9984`、點擊 `(248, 174)`（`0.53s`）
  3. P2-2 `app-adapters/registry.json`＋`discord_formatter.py`：11 個模組全可載入且 `verify_fn` 就緒、3 頁程式碼塊分頁與 `parse=[]` 通過（`0.06s`）
  4. P2-3 `long-task/test_long_task.py`：`2/2 PASS`（`0.03s`）
  5. P2-3 `security-layers/test_security_layers.py`：`3/3 PASS`，呼叫真實 `:8082` Q-LLM（`0.73s`）
  6. P2-5 `remote-agent/test_remote_agent.py`：`5/5 PASS`，實測 `/run/agent-guard/w2.sock` `SO_PEERCRED`（`0.05s`）
  7. P1-5b 3 套進階工程 Grader `--selftest`：`bench1` / `bench2` / `bench3` **3/3 PASS**（`0.81s`）

---

## 四、明確延後與待 Justin 手動項目清單

1. **延後至 Spoke B（3D Factory＋RL 遊戲試玩）**：
   - **P2-4 複雜 3D 遊戲實戰與 RL-0～RL-2**：待後續真實 3D 資產管線與專案需求就緒後再接續實測。
   - **Unity `6000.4.9f1` 授權**：Editor 與 CLI 已就位（P2-2 實測因無 `.ulf` 回傳 `rc=198`），待 Justin 開啟 Unity Hub 登入啟用免費 Personal `.ulf` 授權。
2. **Justin 手動核閱／可選項目**：
   - **見證單簽核**：`coding_agent/m17/{p15/witness_p15.md, p15b/witness_p15b.md, p21/witness_p21.md, p22/witness_p22.md, p23/witness_p23.md, p25/witness_p25.md}`（連同前期 `d1`/`d2`/`d4`/`p12`/`p14`）。
   - **手機 Discord 實測派工**：依 `coding_agent/m17/p25/PHONE_DISPATCH_RUNBOOK.md` 實測手機派工與 W2 Approve/Reject（若啟用急停後需用 `/home/justin/.local/bin/agent-kill --clear` 解鎖）。
   - **Layer 5 Journald FSS（可選，需 `sudo`）**：`/etc/systemd/journald.conf` 目前為 `#Seal=yes`；審查 `coding_agent/m17/p23/enable_journald_fss_manual.sh` 後可手動以 `sudo` 執行並離線保存 verification key。
   - **可選系統套件（盤點未安裝）**：`gamescope`、`vesktop`、`libreoffice-gtk3`（目前分別由沙盒／Flatpak Discord／原生 `SAL_USE_VCLPLUGIN=kf6` 正常取代，如有需求可再手動 `sudo apt install`）。
