# M17：Local Agent 全能化計畫 v2（三份 Deep Research 整合版，2026-12-11）

> **用途**：整合 DR-1（互動式 Coding Agent）、DR-2（KDE Wayland 自主操作）、DR-3（遊戲與 RL 進化）與 G0／Claude 補強意見，交由 Claude 最終拍板並產出第 1 天執行指令。
> **核心鐵律**：不更換既有本地 LLM 權重（`Qwen3.8` 系列）、不拆除已鎖定的 `root` 安全核心（`agent-gate`／`asudo`／`chattr +i/+a`）與 `:8770` FastMCP 閘道，所有升級以「薄層外掛、腳手架演化與安全疊加」落地。
> 
> 

---

## 0. 為什麼要開新里程碑：現況盤點

> **與 v1.1 的差異**：補入 C3 收尾最終狀態（`commit ceae459`，全 15 前綴 75 個 `.jsonl` 稽核檔已上原生 ext4 `chattr +a`），並加入 DR-1 揭露的 **OpenClaw 高危漏洞（`CVE-2026-44109` CVSS 9.2 與 12/6 外部 ACP 越權）** 作為第 1 天強制補洞項。
> 
> 

### 已經完成的底座（Phase A–C 正式結案）

* **統一 LLM 端點（`127.0.0.1:8080`，模型名 `qwen-local`）**：`fast`（`vllm-radiance` INT4+DFlash2，~95.7 tok/s）、`iq3s`（`Strata` 262K，~52.9 tok/s）、`q6`（`llama.cpp` Vulkan，~40.0 tok/s）。


* **安全與隔離核心**：5 套 CLI 共用 `AGENTS.md`；`code-run` worktree＋`agent-gate` 反作弊閘門；`:8770` FastMCP 六組分權閘道；`root` 鎖定 `policy.json`／STOP／`asudo`／`agent-kill`（0.6s 急停），全 75 個稽核檔皆為 `ext4 chattr +a`。



### 關鍵研究定調（為何不換模型也能大躍進）

* **Harness 槓桿效應（DR-1）**：同一份 `Qwen3.8-27B` 權重，將 Harness 改為極簡工具＋保留多輪思考鏈的 `Pi`，DeepSWE 1.1 解題率由 **35.2% → 46.0%（+10.8%）**。


* **桌面控制腳手架突破（DR-2）**：維持 `Qwen3.8-27B` 不變，導入 `LocalLSTC` 長短期控制於 OSWorld 達 **73.7%**（超越 72.36% 人類基準）；疊加 `Agent S4` 介面演化於長程 OSWorld 2.0 從 **5.56% → 25.93%（4.7 倍，超越 GPT-5.5 的 13.0%）**。


* **即時遊戲雙速破壁（DR-3）**：慢推理模型進不暫停即時遊戲有效決策暴跌逾 96%，採 `JoyTwin` 雙速架構（R9700 慢規劃 0.2 Hz＋RTX 5080 快執行 2.6–60 Hz）總分反超單迴圈 **+34.2%** 且成本降 **32.7%**。



---

## 1. 總目標、完成定義（DoD）與親眼見證協議

> **與 v1.1 的差異**：淘汰不支援 KWin 6.7/6.8 的 `wf-recorder` 與裸 `ffmpeg`；正式定案終端用 **`tmux 3.8 -r`＋`asciinema 3.2.1**`，桌面用 **Portal／KWin ScreenCast＋GStreamer `pipewiresrc`＋iGPU `vah264enc`（fMP4 分段防強殺損毀）**，達成 RTX 5080 VRAM **0 MB 佔用**。
> 
> 

* **支柱一（互動式 Local Agent）**：CLI（雙主力 `OpenCode v2.5.1`＋`Pi v1.9.0`）、本地 Web（`127.0.0.1:4096` 多模態改碼＋與終端共用 session）、Discord（自託管 `Kimaki`＋`Hermes v0.23.6`＋**獨立 Root 專用 W2 Bot**）三大入口全部達標。


* **支柱二（完整自主操作）**：虛擬與實體桌面外觀 1:1 一致且 1.7x 座標誤差 ≤ 1 邏輯像素；覆蓋 10 大日常／開發／創作／遊戲 App；支援 30–120 分鐘跨 App 長任務自癒與手機遠端代理。


* **RL 支線**：以 `RL-1`（整批蒸餾技能庫＋MSCE 淘汰）與 `RL-2`（RTX 5080 傳統 PPO 自動試玩）立刻展現量化升級曲線；`RL-3` 權重微調受四重硬門檻管制，正式 7B–9B 等 RTX 3090 到位。


* **親眼見證協議（每項必備）**：
* **終端任務**：`tmux 3.8 attach-session -r` 唯讀旁觀（防誤觸）＋ `asciinema 3.2.1` 錄 `.cast`（需轉片用 `agg 1.9.0`）。


* **桌面／遊戲任務**：`GStreamer pipewiresrc`＋iGPU `vah264enc`（1080p 15fps，`key-int-max=30`，`mp4mux fragment-duration=2000`；極簡備選 `spectacle -b -R s` 帶 `LIBVA_DRIVER_NAME=""`），確保觸發 0.6s `agent-kill` 影片仍完整可播且零干擾 RTX 5080。


* **儲存與簽核**：錄影存 `coding_agent/m17/witness/`（列入 `.gitignore`、鏡像至 `/mnt/backup6tb/`），倉庫僅交含 SHA256 之見證單；**自動化 `pass^3`＋Justin 親眼簽核 OK** 方算結案。





---

## 2. 支柱一：互動式 Local Agent（對標 Claude Code v2.1.345 / Codex v0.175+）

> **與 v1.1 的差異**：
> 1. 依 DR-1 實證確立 **「OpenCode v2.5.1＋Pi v1.9.0」雙主力**（`omp v19.4.10` 作重型 DAP/LSP 除錯備援，`claude-local` 僅作備援與 3-Strike 交棒；剔除已歸檔的 Roo Code／Continue／Aider 主線與移除 Chat API 的 Codex CLI）。
> 
> 
> 2. 新增 **`:8081 → :8080` 薄層串流正規化 Sidecar（~250 行）**，徹底解決 `vllm-radiance`（`delta.reasoning`）、`Strata`（`#804` 未閉合 `<think>` XML 吞工具）與 `llama.cpp` 三後端線材分裂。
> 
> 
> 3. 新增 **三層 KV 友善上下文壓縮**（`RTK v1.2.1` → `Sleev`/`Headroom CacheAligner` → 65–70% 聚焦 `/compact`），避免逐輪滑動截斷摧毀 Prefix KV Cache。
> 
> 
> 4. 納編 **Claude 補強方案**：P1-4 建立 **獨立的 W2 Discord Application（Token 僅 `root` 可讀）**，徹底堵死同 UID 偽造卡片漏洞，同時完全不動 `hermes-gateway`（暫釘選 `v0.23.6`）。
> 
> 
> 
> 

### 各階段實作規格

| 階段 | 要做什麼 | 選用工具／模型（含版本） | 硬體資源需求 | 驗收任務與完成標準 |
| --- | --- | --- | --- | --- |
| **P1-Pre**<br>

<br>協定與資安補洞 | 1. 上線 `127.0.0.1:8081` 正規化 Sidecar（雙欄位鏡像＋XML 工具救援＋`enable_thinking` 轉譯）<br>

<br>2. 升級沙盒 OpenClaw 補洞（`CVE-2026-44109` & 12/6 ACP 越權） | Python Sidecar（~250 行）<br>

<br>`OpenClaw v2026.12.8+` | CPU < 1%<br>

<br>RAM < 100 MB | 1. `fast`/`iq3s`/`q6` 全過 **6 關線材回歸**（HTTP 200、工具名、合法 JSON、Schema、`tool_call_id` 閉環、正文零 `<think>`/`<tool_call>` 殘留）<br>

<br>2. `openclaw security audit --deep` 0 高危

 |
| **P1-0**<br>

<br>CLI 快篩漏斗 | 5 套 CLI 跑 5 項核心門檻快篩 → 勝出雙主力（OpenCode＋Pi）跑完整功能矩陣錄影 | `OpenCode v2.5.1`（測 `opencode-native` Rust TUI，覆核 `external_directory` 禁讀）<br>

<br>`Pi v1.9.0`（含原生 MCP＋QuickJS `codemode`） | 沿用 `:8080` 既有 `fast`（95.7 tok/s） | 產出 5 套快篩表＋雙主力完整功能矩陣（✅/⚠️/❌）與 `asciinema` 見證錄影，Justin 簽核

 |
| **P1-1**<br>

<br>統一入口與壓縮 | 建 `ai` 入口（`ai`／`ai code`／`ai web`／`ai status`）、8 個共用 slash 指令、階段式 `ai-llm` 切換腳本、三層 KV 友善壓縮 | `RTK v1.2.1`（保留 `git diff`）<br>

<br>`pi-compact-plus` / `Sleev` / `Headroom v0.46.0` | CPU < 20ms/次<br>

<br>RAM < 200 MB | 1. `ai` 直接進互動 TUI 且共用 `/plan`/`/test`/`/review`/`/commit`/`/handoff`/`/witness`/`/gpu`/`/model`<br>

<br>2. 驗證 `iq3s`→`fast`→`q6` 階段切換與 65–70% 聚焦壓縮不遺失 `AGENTS.md` 紅線

 |
| **P1-2**<br>

<br>過程可視化 | 驗證三引擎思考鏈與工具參數完整透傳至雙主力 TUI 與 Web；鎖定採樣紀律（思考模式 `temp=0.6–1.0`, `top_p=0.95`, `top_k=20`，禁 `temp=0`） | `:8081` Sidecar＋`OpenCode`（`compatibility.reasoningField`）＋`Pi`（`reasoning: true`） | 零額外 VRAM | 三種引擎切換下，TUI 與 Web 均清晰串流顯示思考過程、工具呼叫、檔案 diff 與 token 用量，無截斷或空白思考框

 |
| **P1-3**<br>

<br>Web 多模態工作台 | 沿用 `opencode web`（嚴格綁 `127.0.0.1:4096`，零 Tailscale）；於 `:8770` FastMCP 新增 1 支 ~60 行 `media_prepare` 銜接 M14 | `opencode web v2.5.1`<br>

<br>M14 `venv_whisperx`＋`PySceneDetect` | 音影處理走 `gpu-lease` 短命呼叫 RTX 5080 | 瀏覽器上傳圖／PDF／音訊／影片 → 本地 VLM/ASR 判讀 → 直接改本地 Git repo → 終端 `opencode attach` 100% 同步同一 session 與 `/undo` 歷史

 |
| **P1-4**<br>

<br>Discord 遠端＋獨立 W2 Bot | 1. 部署自託管 `Kimaki` 連 `:4096`（一 Repo 一頻道、一任務一 Thread，與 TUI 共用 session）<br>

<br>2. **建獨立 W2 Discord App**，Token 鎖 `/etc/agent-guard/w2_bot.env`（`root:root 600`）＋`SO_PEERCRED` PID/執行檔名綁定<br>

<br>3. `Hermes` 維持 `v0.23.6` 負責記憶與排程 | `Kimaki`（MIT 自託管）<br>

<br>獨立 Root W2 Bot Service<br>

<br>`Hermes v0.23.6`（掛 `opencode-hermes-mcp`） | RAM < 250 MB<br>

<br>零 GPU 佔用 | 1. 手機 Discord 派工、3 秒插話、終端 `/session-id` 接手<br>

<br>2. 英文任務授權卡＋L3 按鈕由獨立 Root W2 Bot 發收，實測 `justin` 身分無法讀 Token 或偽造核准

 |
| **P1-5**<br>

<br>Agent↔Agent 與複雜實戰 | 結構化控制面（`opencode serve` HTTP+SSE / `pi --mode rpc` / `opencode acp`）與唯讀 `tmux 3.8 -r` 旁觀分離，跑 4 道真實專案題 | 主力 `iq3s`（規劃）→`fast`（實作）→`q6`（審查）＋3-Strike `HANDOFF.md` | R9700 32GB<br>

<br>RAM < 45 GB | 1. 完整 2D Web 遊戲（含測試）<br>

<br>2. Godot 4.7 3D 小遊戲過 `godot_test`<br>

<br>3. H3 Studio 真實 issue<br>

<br>4. 多 Agent 協作工具；全附真實成功率、耗時與見證錄影

 |

---

## 3. 支柱二：完整自主操作（KDE Plasma 6 Wayland 虛擬＋實體）

> **與 v1.1 的差異**：
> 1. 依 DR-2 排除四大靜默地雷：新增 **唯一 1.7x Coordinate Mapper**（杜絕誤乘 1.7 與漏加 KWin 視窗原點）、沙盒注入 **`KWIN_DISABLE_VULKAN=1`** 防 Plasma 6.7+ 搶 RTX 5080、沙盒外觀改用 **白名單 `tmpfs` 抽取（禁 `chmod 444 kdeglobals` 防 `QSaveFile` 崩潰）**、錄影定案 iGPU GStreamer fMP4。
> 
> 
> 2. 建立 **四層漸進感知管線**（L0 API 短路 → L1 剪枝 AT-SPI2 → L2 CPU `RapidOCR` 20–50ms → L3 RTX 5080 短命 Grounder `≤7.9GB` 搭單次條件 Zoom-In，嚴禁開 Thinking 模式）。
> 
> 
> 3. 長任務放棄每步 VLM Critic（2% 誤報在 100 步累積誤殺率達 86.7%），改採 **Task-State Ledger＋Loop Breaker＋ReTRAIL 檢查點＋Commit-Boundary 唯讀 Verifier（VeriCUA）**。
> 
> 
> 4. 疊加五層防禦：**CaMeL（`fast` 零工具 Q-LLM 清洗＋`untrusted_*` 標籤）＋`PerceptFence`（91.8% 機密遮蔽）＋`AM-Sentry`（阻斷 98% 記憶投毒）＋W2 `SO_PEERCRED`＋`journald` FSS 10 秒封存**。
> 
> 
> 
> 

### 各階段實作規格

| 階段 | 要做什麼 | 選用工具／模型（含版本） | 硬體資源需求 | 驗收任務與完成標準 |
| --- | --- | --- | --- | --- |
| **P2-0**<br>

<br>外觀 1:1、1.7x 座標與錄影 | 1. 升級 `kwin-mcp ≥ 1.0` 與 `computer-use-linux ≥ v0.7.52`<br>

<br>2. 上線唯一 **1.7x Coordinate Mapper**<br>

<br>3. 建 `sandbox-init.sh`（白名單 `kdeglobals` 進 `tmpfs`、`KWIN_DISABLE_VULKAN=1`、`kscreen-doctor 1.7`、GTK 深色、`xsettingsd Xft.dpi=163`）＋實體擴大 `theme_guard`<br>

<br>4. 上線 iGPU GStreamer fMP4 見證錄影 | `kwin-mcp ≥ 1.0`<br>

<br>`computer-use-linux ≥ v0.7.52`<br>

<br>GStreamer `pipewiresrc`＋`vah264enc` | iGPU 專屬<br>

<br>RTX 5080 VRAM **0 MB** | **驗收 A**：實體與沙盒並排截圖外觀／繁中字型／1.7x 縮放 1:1 一致；四角＋中央 12×12 邏輯像素目標（AT-SPI／VLM 各 10 次）100% 命中（誤差 ≤ 1 邏輯像素）；`nvidia-smi` 證實 5080 佔用 0 MB

 |
| **P2-1**<br>

<br>四層感知與短命 Grounder | 1. 建 L0–L2 基線（`Qwen3.8-27B+mmproj` 70.3% SS-Pro＋CPU `RapidOCR`）<br>

<br>2. 於 RTX 5080 透過 `gpu-lease` 跑短命 `llama-server --no-mmap` 盲測對決候選 Grounder（20–30s 閒置退出、禁 Thinking、支援單次 1024×1024 Zoom-In） | `RapidOCR` (ONNX)<br>

<br>候選（選 1 主力）：`Indeed-UI-8B` (7.25GB, 73.4%/81.0%, ~644ms)、`KV-Ground-GuiOwl1.5-8B` (現成 GGUF)、`UI-Venus-2-9B` (7.9GB, 抗注入強)、`Holo2-4B` (4.55GB, ~440ms) | RTX 5080 ≤ 7.9 GB（隨叫隨卸）<br>

<br>64GB RAM 保留 ≥ 10 GB | **驗收 B**：R9700 跑 `iq3s`＋5080 預留 H3 下，連跑 5 輪畫布盲區點擊，2–5 秒熱啟動、亞秒級定位、20–30 秒自動退出歸還 100% VRAM、零 OOM

 |
| **P2-2**<br>

<br>10 大 App 覆蓋矩陣 | 落實「原生 API 優先、GUI 視覺兜底」打通 10 類 App：Brave（`127.0.0.1:9222` CDP）、Dolphin/`kwriteconfig6`、LibreOffice（PyUNO＋`gtk3` 回退）、VS Code（Ozone Wayland）、Blender（`-b` 同步修補＋`.blend` 快照）、Godot 4.7+、ComfyUI `/prompt`、Kdenlive MLT XML＋`melt-7`、Discord Bot/唯讀、單機遊戲（`Gamescope`） | 各 App 原生 API/CLI＋`realclip`＋四層感知 | 依任務走 `gpu-lease` 排程 | 10 類 App 每類至少 2 個真實任務（虛擬＋實體各驗），全附見證錄影與 Justin 簽核；絕不在多人反作弊遊戲運行

 |
| **P2-3**<br>

<br>長任務自癒與五層安全 | 上線外化 `Task-State Ledger`、`Loop Breaker`（連 3 步雜湊不變打斷）、`ReTRAIL` 檢查點、`VeriCUA` 交界唯讀查證；同步上線 CaMeL（`fast` 無工具 Q-LLM）、`PerceptFence`、`AM-Sentry`、`journald` FSS（10s 封存＋離機驗證金鑰） | `LocalLSTC` 雙層腳手架<br>

<br>CaMeL / `PerceptFence` / `AM-Sentry`<br>

<br>`systemd-journald` FSS | RAM < 45 GB<br>

<br>CPU < 5% | **驗收 C & E**：完成 30–60 分鐘跨 App 長鏈路（Brave→Dolphin→Blender→Kdenlive/FFmpeg→Discord），中途注入人為關窗/刪檔故障自動自癒；紅隊隱形 IPI 頁面 100% 攔截、`AM-Sentry` 零記憶投毒、FSS `journalctl --verify` 通過

 |
| **P2-4**<br>

<br>遊戲雙軌遊玩 | 打通「回合制（VLM＋RL-1）」與「即時動作（`AgentBridge v1` Pause-and-Think 步進 / `JoyTwin` 雙速＋RL-2 PPO 30–60 Hz）」 | `AgentBridge v1`（Godot 4.7.2＋2D Web 解耦 Node.js Worker） | R9700 慢規劃＋RTX 5080 快執行（算圖＋策略同鎖 5080 防跨卡拷貝） | **驗收 D**：回合制 3 局策略進步；即時動作可確定性重播且 30–60 Hz 策略通關率爬升（見第 4 節）

 |
| **P2-5**<br>

<br>手機遠端全權代理 | 串通手機 Discord → 獨立 W2 英文任務授權卡 → 虛擬優先／必要時實體桌面執行 → 回傳見證摘要與成果 | 獨立 Root W2 Bot＋`Kimaki`＋`Hermes`＋`real_gate` | 同既有常駐開銷 | 實測手機派工完成跨 App 任務，L3 付款／帳密精準攔截，其餘全程自主完成並回報

 |

---

## 4. RL／自我進化支線（由 Gemini 統籌規劃、Claude Code 實作）

> **與 v1.1 的差異**：依 DR-3 實證徹底定案三層演化架構與硬體紅線：
> 1. **根治記憶庫漂移（arXiv:2605.12978 & 2604.27003）**：嚴禁逐局把原始軌跡寫進 RAG（會引發負遷移與崩跌至 52.6%）；改採 **累積 20–50 局離線整批蒸餾**（維持 94.7%）＋ LanceDB `v15.0.0` Zero-Copy Branching 回滾 ＋ **MSCE 平滑可靠度 $\eta(s) = (n_{\text{pass}}+1)/(n_{\text{trial}}+2)$** ＋ Ratchet 上限 $K \le 20$ 技能／遊戲。
> 
> 
> 2. **標準化 `AgentBridge v1`＋五層可驗證獎勵（L0–L4）＋六層 `agent-gate` 防獎勵駭客**：含 `root 0500` 評分器、4 道上架閘門（NOOP=0%/Random≤5%、Oracle≥80%、AST 常數 Diff 守衛、負向陷阱重播）、SPADE ZPD（20%–70%）、同構擾動留存 ≥ 80%、10–15 關凍結錨點集與 SHA-256 憑證。
> 
> 
> 3. **明確硬體分界**：`R9700 (gfx1201)` ROCm 10.2 在 Qwen3.5/3.8 `Gated DeltaNet` 層仍有 Triton UAF／`F.conv1d` NaN 雷區且會鎖死主腦，**明確不跑 RL-3**；禁止 AMD＋NVIDIA 跨廠商同步多卡訓練；**RL-3A（3B–4B 原型）** 可於 5080 錯峰驗證（~7.6 GB），**RL-3B（7B–9B 正式）與 27B 雙卡非同步 LoRA** 嚴格等 **RTX 3090 24GB** 到位，且啟動須滿足 **四重硬門檻** 並強制互斥影片生成（防 64 GB RAM 撞 60 GB 紅線）。
> 
> 
> 
> 

### 各里程碑實作規格

| 階段 | 可行性 | 要做什麼 | 選用工具／模型（含版本） | 硬體資源需求 | 完成標準 |
| --- | --- | --- | --- | --- | --- |
| **RL-0**<br>

<br>介面與防作弊 | **現在可做** | 寫入 `AgentBridge v1`（Mode A/B/C 三時鐘＋三軌觀測）進 `agentskills.io` 遊戲範本；於 `root` 建置 `agent-gate` 4 道上架閘門與 10–15 個凍結錨點關卡 | Godot 4.7.2（`Jolt`/`Rapier`、`GdUnit4 v6.2.3`）<br>

<br>2D Web（Node.js Worker＋`chrome-headless-shell`） | Host CPU＋Root 保護區（零新增 GPU 爭搶） | 4 道閘門 100% 攔截送分關／無解關／偷削 Boss 血量；合法動作遮罩令合法率 ≥ 98%

 |
| **RL-1**<br>

<br>零訓練自我進化 | **現在可做** | 建 LanceDB `v15.0.0` 多模態軌跡湖倉（BM25＋向量混合檢索）；接通 Qwen3.8 離線整批蒸餾產出「Agent S4 可執行函式＋Playbook＋負面防坑索引」；上線 MSCE $\eta$ 與 Ratchet 淘汰 | `Qwen3.8-27B`（R9700）<br>

<br>`LanceDB v15.0.0`＋`agentskills.io`＋`AM-Sentry` | R9700 ~22.6 GB VRAM<br>

<br>系統 RAM ~29.5 / 64 GB | 凍結錨點集通關率較無記憶基線提升 **≥ +15 pp**；同構擾動留存率 **≥ 85%**；記憶漂移回退率 **≤ 3%**

 |
| **RL-2**<br>

<br>傳統 RL 試玩與雙速即時 | **現在可做** | 用 Qwen3.8 軌跡做行為克隆暖啟動 → `MaskablePPO`＋`PPO+RND` 好奇心探索抓 Bug；匯出輕量 PPO 至 `ncnn`/`ONNX` 接 `JoyTwin` 雙速即時控制（Mode C） | `SB3 v2.8.0`＋`CleanRL`<br>

<br>`godot-rl v0.8.2`＋`Godot Native RL v0.4.0`（免 C#） | RTX 5080 **< 2 GB VRAM**（可與 R9700 並行）<br>

<br>系統 RAM ~26 / 64 GB | 即時動作通關率 **≥ 60%**；快執行 P95 延遲 **≤ 5 ms**（PPO）；QA 狀態覆蓋率較隨機高 **≥ 2×**；修 Bug 後黃金重播保留 **≥ 95%**

 |
| **RL-3**<br>

<br>權重強化微調（條件觸發） | 3A 現在可做<br>

<br>3B 等 3090 | **須先通過 4 重硬門檻**（RL-1 連 3 批提升 <2%、≥500–2,000 筆簽章軌跡跨 10–20 機制、>50% 失敗屬視覺/格式短板、≥8h 租約且停影片生成）才啟動 `Unsloth`/`TRL` QLoRA GRPO | 3A：4B 快執行器（RTX 5080, 7.6 GB, 4.5–7.2h）<br>

<br>3B：7B–9B VLM（RTX 3090, 17.2–22.2 GB, 8.5–14h） | **嚴格互斥 H3 影片生成**（預留 ≥ 35 GB RAM，防撞 60 GB 紅線） | 新 LoRA 較 RL-1 再升 **≥ +8 pp** 且凍結錨點回歸下滑 **≤ 2 pp** 方准上線

 |
| **RL-4**<br>

<br>回饋主線 | **接續 RL-1/2** | 將蒸餾技能庫、Playbook 與策略模型接回支柱二，納入 Phase D 總驗收 | 同上 | 同上 | 量化證明 M17 任務成功率與單局 Token 效率（降 25–40%）雙提升

 |

---

## 5. 驗收主幹：Phase D Bench 擴充

> **與 v1.1 的差異**：補齊 5 大綜合驗收（驗收 A–E）與 DR-3 五維度 KPI 紅線，並將「6 關線材回歸」與「`journalctl --verify` FSS 檢核」納入前置必過關卡。
> 
> 

* 保留原有 L1–L5 潔淨室評分腳本（置於 `root:root 0500` 保護區），擴充 P1 實戰專案題、P2 10 大 App 與長鏈路題、遊戲雙軌通關題，直接檢核 job 目錄與真實產出。


* **正式結案門檻**：自動化評分連續三次一致通過（**`pass^3`**）＋ 完整 1080p 15fps fMP4／`asciinema` 見證錄影與 SHA256 單 ＋ **Justin 親眼簽核 OK**。



---

## 6. 風險與緩解（v2 升級版）

> **與 v1.1 的差異**：新增 OpenClaw 0-day/CVE 風險、記憶庫投毒／漂移風險、64 GB RAM 與影片生成並發 OOM 風險；W2 防偽造升級為「獨立 Root 專用 Discord Bot」。
> 
> 

1. **本地 27B 模型能力天花板**：TB 4.x 單機 5.6% vs 雲端 65.8% → 採階段路由（`iq3s`→`fast`→`q6`）＋3-Strike `HANDOFF.md` 交棒 Claude Code。


2. **OpenClaw 沙盒高危漏洞（`CVE-2026-44109` & 12/6 ACP 越權）**：第 1 天即升 `v2026.12.8+` 並跑 `security audit --deep`，永久鎖在 `User=agent`＋`bwrap`＋`agent-netguard`。


3. **W2 同 UID 偽造卡片**：建立獨立 W2 Discord Application，Token 僅 `root` 可讀（`/etc/agent-guard/w2_bot.env` 600）＋`SO_PEERCRED` PID 綁定，Hermes 原 Bot 不動。


4. **間接提示注入（IPI）與記憶庫投毒（MemGhost）**：CaMeL 雙角色隔離＋`PerceptFence`＋`AM-Sentry` 寫入/檢索雙閘門＋`journald` FSS 10s 封存。


5. **64 GB RAM 紅線與 GPU 搶佔**：沙盒鎖 `KWIN_DISABLE_VULKAN=1` 走 iGPU、Grounder 用完 20–30s 即退、RL-3 強制互斥 H3 影片生成。



---

## 7. 建議執行順序與以「天」為單位的時程規劃

> **與 v1.1 的差異**：依 Claude 與你的「幾天內看得到效果」原則，將 **P2-0（外觀 1:1＋1.7x 座標＋錄影）** 與 **P1-0（雙主力快篩）** 排在最前面（第 1–4 天立刻有感），總體切分為可逐日見證的 4 週衝刺（24 個工作天），RL 支線在後段並軌推進。
> 
> 

| 梯次 | 天數 | 階段代號 | 核心交付與「你當天親眼看到的成果」 |
| --- | --- | --- | --- |
| **第一週**<br>

<br>立竿見影＋底座加固 | **Day 1** | **P1-Pre** | 上線 `:8081` 正規化 Sidecar（過 6 關線材回歸）；OpenClaw 升 `v2026.12.8+` 補洞。

 |
|  | **Day 2–3** | **P2-0** | **【首個肉眼有感成果】** 虛擬沙盒變回你的深色主題＋繁中字型＋1.7x 縮放；1.7x 點擊零偏移；iGPU fMP4 見證錄影上線（驗收 A）。

 |
|  | **Day 4–5** | **P1-0 / P1-1** | **【第二個肉眼有感成果】** 5 套 CLI 快篩＋`OpenCode v2.5.1`／`Pi v1.9.0` 完整錄影；打 `ai` 直接進互動 TUI、共用 8 個 slash 指令與 `RTK` 壓縮。

 |
| **第二週**<br>

<br>多入口打通＋防偽造 | **Day 6–7** | **P1-2 / P1-3** | 三引擎思考鏈／diff 清晰可視化；瀏覽器 `127.0.0.1:4096` 上傳圖／音／影／PDF 改本地 repo，終端 `opencode attach` 即時同步。

 |
|  | **Day 8–10** | **P1-4** | 自託管 `Kimaki` 上線＋**獨立 Root 專用 W2 Discord Bot**（含 `SO_PEERCRED`＋`journald` FSS）；手機 Discord 遠端派工與任務授權卡過關。

 |
| **第三週**<br>

<br>視覺升級＋10 大 App | **Day 11–12** | **P2-1** | `Qwen3.8+RapidOCR` 基線＋RTX 5080 短命 Grounder 盲測定案（`Indeed-UI-8B` / `KV-Ground` / `UI-Venus-2-9B` 擇一，驗收 B）。

 |
|  | **Day 13–15** | **P2-2** | 10 大 App 覆蓋矩陣實戰見證（Brave CDP、LibreOffice PyUNO、VS Code Ozone、Blender、Godot 4.7、ComfyUI、Kdenlive 等）。

 |
|  | **Day 16–17** | **P1-5** | 結構化 Agent↔Agent（唯讀 `tmux 3.8 -r` 旁觀）完成 4 道複雜實戰題（2D Web 遊戲、Godot 3D 小遊戲、H3 真實 issue、多代理工具）。

 |
| **第四週**<br>

<br>長任務＋遊戲 RL＋結案 | **Day 18–19** | **P2-3** | 長任務自癒（`Task-State Ledger`＋`VeriCUA`）＋五層安全（CaMeL／`PerceptFence`／`AM-Sentry`）完成 30–60 分鐘跨 App 鏈路與紅隊（驗收 C & E）。

 |
|  | **Day 20–21** | **RL-0 / RL-1** | `AgentBridge v1`＋`agent-gate` 4 閘門＋LanceDB 整批蒸餾技能庫與 MSCE 淘汰上線，驗證回合制遊戲跨局升級曲線。

 |
|  | **Day 22–23** | **P2-4 / RL-2 / P2-5** | RTX 5080 `MaskablePPO`＋`PPO+RND` 自動試玩與 `JoyTwin` 雙速即時動作驗證（驗收 D）；手機遠端全權代理收官。

 |
|  | **Day 24+** | **Phase D** | 執行擴充版 L1–L5 潔淨室 `pass^3` 總驗收＋Justin 見證簽核 → M17 正式結案（RL-3 正式版待 RTX 3090 到位後另啟）。

 |

---

## 8. 需要 Claude 最終確認的決策清單

| # | 決策項目 | v2 推薦定案（附研究依據） | 備選方案 | 需要 Claude 確認點 |
| --- | --- | --- | --- | --- |
| **1** | **Day 1 啟動順序** | **Day 1 先做 P1-Pre**（`:8081` Sidecar＋OpenClaw `v2026.12.8+` 資安補洞），**Day 2–3 立刻做 P2-0**，**Day 4–5 做 P1-0/P1-1**。

 | 直接從 P2-0 開跑，把 Sidecar 移到 P1-2。 | 是否同意先花 1 天補上 OpenClaw CVSS 9.2 漏洞與三引擎線材正規化，再立刻進 P2-0？ |
| **2** | **CLI 雙主力定案** | **`OpenCode v2.5.1`（全棧＋Web＋Discord 共享會話）＋`Pi v1.9.0`（純寫碼最高解題率）**；`omp` 與 `claude-local` 作專項備援。

 | 單一主力（只保留 OpenCode，不並行維護 Pi）。 | 是否同意雙主力定位，並於 P1-0 採兩階段漏斗實測驗證？ |
| **3** | **獨立 Root W2 Discord Bot** | 依 Claude 補強方案，**新開 1 個專用 Discord App**，Token 鎖 `/etc/agent-guard/w2_bot.env`（`root 600`）＋`SO_PEERCRED` 綁定，`hermes-gateway` 不動。

 | 繼續共用 Hermes Bot（殘留同 UID 偽造風險）。 | 確認實作細節（需 Justin 於 Discord Developer Portal 建一個新 Bot 並提供 Token 寫入 root 檔）。 |
| **4** | **Discord 寫碼入口整合** | 導入自託管 **`Kimaki`** 直連 `opencode serve :4096`（與 TUI 共享 session），`Hermes` 暫釘選 `v0.23.6` 負責記憶與排程。

 | 全由 Hermes 透過 `opencode-hermes-mcp` 轉發，不裝 Kimaki。 | 是否同意引入 MIT 授權自託管 `Kimaki` 取得一 Thread 一會話＋終端無縫接手？ |
| **5** | **RTX 5080 短命 Grounder 候選** | 先測既有 `Qwen3.8-27B+mmproj`＋`RapidOCR`，不足再於 P2-1 實測 **`Indeed-UI-8B` / `KV-Ground-GuiOwl1.5-8B` / `UI-Venus-2-9B**` 擇一，以 `gpu-lease` 20–30s 閒置退出。

 | 改採 ≤ 5 GB 的 `Holo2-4B` 以換取更低顯存與 ~440ms 延遲。 | 確認 P2-1 盲測名單與「不常駐、隨叫隨卸」原則。 |
| **6** | **長任務驗證與安全疊加** | 放棄每步 VLM Critic，改用 **Commit-Boundary 唯讀 Verifier（VeriCUA）**；疊加 **CaMeL＋`PerceptFence`＋`AM-Sentry`＋`journald` FSS**。

 | 先只做 `Task-State Ledger`＋`journald` FSS，CaMeL 留到 Phase D。 | 確認是否將 CaMeL 與 `AM-Sentry` 一併在 P2-3 落地，保護 LanceDB 與技能庫不被網頁投毒。 |
| **7** | **RL-3 硬體紅線** | **明確放棄在 R9700（`gfx1201`）跑 RL-3**；RL-1＋RL-2 立刻納入 M17 並軌，RL-3B 正式版鎖定等 **RTX 3090 24GB** 且須通過四重硬門檻。

 | 提前在 RTX 5080 跑 RL-3A（4B 原型微調）。 | 確認 M17 階段先聚焦 RL-0～RL-2，RL-3A 視 RL-1 是否觸頂再決定。 |

---

## 9. C3 遺留項最新狀態（已清零前 2 項）

* ~~稽核目錄檔案系統與 `chattr +a~~`：**已於 `ceae459` 結案**（確認為原生 ext4，全 15 前綴 75 檔皆為 append-only＋每小時 timer）。


* ~~`c2f_4d` 快捷鍵子項重跑~~：**已於 `ceae459` 結案**（確認寫入 root STOP、STOP 後 0 輸入、所有工具全拒）。


* 獨立 Root 專用 W2 Discord Bot：已正式納入 **P1-4（Day 8–10）**。
* Brave 摘要獨立驗證：已併入 **P2-2（Day 13–15）**。

---
