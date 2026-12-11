# M17：Local Agent 全能化計畫 v1.1（Claude 草案＋Gemini G0 審查修訂，2026-12-11）

> 用途：作為 DR-1／DR-2／DR-3 三份 Deep Research 的權威基準文件，研究完成後整合為 v2 交由 Claude 最終定案，再交給 Claude Code 動工。 定位：主專案 04 號對話「Phase A→D」的強化版。Phase A–C 已打好安全與工具底座，M17 的目標是讓 Justin **親眼看到** local agent 真的好用，而且真的能代替他操作電腦。

### v1 → v1.1 修訂摘要（Gemini G0 審查納入）

1. **更正本地推理引擎與速度基準**：明確區分統一端點 `127.0.0.1:8080` 底下的三套引擎（`fast` vllm-radiance \~95.7 tok/s、`iq3s` Strata 262K \~52.9 tok/s、`q6` llama.cpp Vulkan \~40.0 tok/s）。  
2. **補齊 KDE Plasma 6 Wayland 1.7x 小數縮放座標校正**（P2-0／P2-1／DR-2）。  
3. **保護 Hermes 既有受信任技能權限**：不將整個 `hermes-gateway` 換 UID，改為僅將 W2 核准驗證與收據簽發器獨立成 root／專用系統服務（P1-4／第 6 節）。  
4. **遊戲操作分軌**：區分「回合制／慢節奏（VLM＋RL-1）」與「即時動作（引擎暫停步進 API 或 RL-2 小網路 30–60 Hz）」（P2-4／第 4 節）。  
5. **Agent↔Agent 控制面與展示面分離**：控制面優先走結構化協議（無頭 JSON／`opencode serve` API／ACP），展示面同步串流至 `tmux` 供見證（P1-5）。  
6. **移除 Tailscale 選項**：對齊工作站既定原則，Web 工作台僅綁 `127.0.0.1`，遠端一律走 Discord（P1-3）。  
7. **P1-0 改採兩階段漏斗實測**：先以 5 項核心門檻快篩 5 套 CLI，再對勝出的主力 1 套＋備援 1 套執行完整矩陣錄影。  
8. **GUI Grounding VLM 顯存節制**：先實測既有 `iq3s`／`Qwen3.8-27B + mmproj`，不足才於 RTX 5080 以 `gpu-lease` 短命載入 2B–7B 專用定位模型（P2-1）。  
9. **補齊見證錄影儲存與排除 Git 規範**：錄影採 1080p 15fps H.264/HEVC，加入 `.gitignore` 不進 GitHub／Drive，僅保留見證單與 SHA256，影片檔鏡像至 `/mnt/backup6tb`（第 1 節）。

---

## 0\. 為什麼要開新里程碑：現況盤點

### 已經完成的（底座）

- **統一 LLM 端點（`127.0.0.1:8080`，模型名 `qwen-local`）**：  
  - `fast`（`vllm-radiance` INT4＋DFlash2）：約 95.7 tok/s，日常寫碼主力；  
  - `iq3s`（`Strata` 引擎，262K context）：約 52.9 tok/s，可與 RTX 5080 H3 併存零 OOM；  
  - `q6`（`llama.cpp` Vulkan）：約 40.0 tok/s，最高精度基準。  
- **5 套 CLI**：`opencode`（server 4096＋web）、`pi-local`、`omp-local`、`hermes-local`、`claude-local`，全部接入 `:8080` 與共用 `AGENTS.md`／`skills`。  
- **反作弊閘門**：`agent-gate`、`code-run` worktree 隔離、三振交棒（`.agent/HANDOFF.md`）。  
- **MCP 閘道** `127.0.0.1:8770` 的工具組：`knowledge`、`web`、`web-read`、`create`（Blender＋FFmpeg QC）、`game`（Godot）、`desktop`（沙盒虛擬 KWin＋iGPU 截圖）、`real`（實體桌面 Action Gateway）。  
- **C3 代理人模式**：安全核心（STOP、政策、稽核、`asudo`、`sudoers`）由 root 鎖定。agent 可自主執行 sudo。L3 只剩付款、金融與帳密；卡號、CVV 和密碼管理器永遠硬擋。`agent-kill` 0.6 秒內生效。

### Justin 指出、而且確實還沒做到的（M17 要補）

1. **互動式 CLI 從來沒有被「當成產品」驗收過。** 目前都是 `code-run` 以非互動模式跑完即結束，尚未親眼見證在 console 輸入統一關鍵字進入 TUI、使用 slash command、管理 MCP、清楚檢視思考與工具呼叫、中途插話並完成複雜專案。  
2. **網頁版沒有被驗收。** `opencode web` 雖已常駐，但未測過「上傳圖片、音訊、影片、PDF → 對話理解 → 修改本地專案」的完整閉環。  
3. **自主操作只示範過很淺的動作**：僅在 Kate 打字、Konsole 跑 `df`、Dolphin 分類檔案；複雜跨 app、看圖判斷與遊戲遊玩皆未展示。  
4. **外觀不一致與縮放差異。** 虛擬桌面沙盒使用全新 HOME，為 KDE 預設 Breeze Light 與 100% 縮放；Justin 的實體桌面為深色主題與 1.7x 小數縮放。兩端不一致會導致視覺操作與座標偏移。  
5. **Hermes、OpenClaw 與 Discord bot 尚未整合成「遠端任務指揮入口」。**

---

## 1\. 總目標與完成定義（Definition of Done）

### 支柱一：互動式 Local Agent

在 console（TUI）、網頁、Discord 三個入口都能做到以下幾件事：

- 下自然語言指令、slash command、`@檔案`；上傳多媒體（圖／音／影／PDF）。  
- 清楚看到模型的思考過程（reasoning）、工具呼叫與結果、檔案 diff 和進度。  
- 中途插話、核准或拒絕、回到上一個檢查點（rewind）。  
- 完成**複雜**專案（多檔案、多步驟、有測試）。

另外要支援兩種操作方式：

- **人類驅動**：Justin 手動下指令。  
- **Agent 驅動**：一個 agent 透過結構化協議（或必要時透過 PTY）驅動另一個 CLI 下指令、讀回覆、再追問，並同步於 `tmux` 呈現讓 Justin 全程旁觀。

### 支柱二：完整自主操作

在虛擬和實體桌面，agent 都能代替 Justin 完成電腦上各類 app 的真實任務：

- 滑鼠、鍵盤、看圖判斷、跨 app 串接、長時間任務；  
- 執行並遊玩 agent 自己寫出來的 2D／3D 遊戲；  
- 虛擬與實體畫面外觀（深色主題、字型、1.7x 縮放）完全一致且座標零偏移。

### RL 支線

agent 在自己或其他模型做的遊戲與任務環境裡反覆練習，表現可量化提升，像玩家升級一樣。

### 親眼見證協議（每一項驗收都適用）

- **CLI 任務**：在 `tmux` 共享 session 執行，Justin 可即時 `tmux attach` 觀看，同時用 `asciinema` 錄影。  
- **桌面任務**：無人值守螢幕錄影（規格上限 1080p 15fps H.264/HEVC，工具依 DR-2 結論定案），存於 `coding_agent/m17/witness/`。  
- **錄影檔不進 Git**：影片檔加入 `.gitignore`（不推 GitHub／Google Drive），同步鏡像至 `/mnt/backup6tb/`；倉庫內僅提交見證單（任務、輸入、完成標準、錄影路徑、SHA256、結果）。  
- **只有 Justin 在見證單簽核 OK 才算通過。** `agent-gate` PASS 和自動評分只是前置條件。

---

## 2\. 支柱一：互動式 Agent

### 2.1 功能對標矩陣（以 Claude Code、Codex CLI 為基準；最新功能清單由 DR-1 補齊）

| 類別 | 必備功能 |
| :---- | :---- |
| 互動 | 串流輸出、可以中途插話或中斷、多輪對話、session 續接與歷史、`/compact` 壓縮 |
| 可視化 | 思考內容（reasoning）、工具呼叫與結果、檔案 diff、todo／計畫清單、token 與 context 用量 |
| 指令 | 內建 slash command（`/help`、`/model`、`/mcp`、`/clear`、`/compact`、`/review`、`/init`…）、**自訂 slash command**（從檔案載入，5 套 CLI 共用一套）、`@檔案`、`!shell` |
| 權限 | plan 模式、逐步核准、自動模式；與 C3 的 `asudo` 和 W2 一致 |
| 擴充 | MCP 管理、hooks、skills、subagent／平行任務、`AGENTS.md` 記憶 |
| 安全網 | 檢查點與 rewind、git 整合（分支、commit、PR 描述） |
| 多模態 | 貼圖、附圖、PDF；音訊走本地 ASR、影片走關鍵幀加 VLM |
| 無頭 | `-p` 非互動、JSON 輸出（給 Agent↔Agent 和評分腳本用） |

### 2.2 階段

- **P1-0 能力實測（兩階段漏斗，見證式）**：  
  1. **快篩階段**：5 套 CLI 先實測 5 項核心門檻（串流思考顯示、tool call 穩定度、自訂 slash command、MCP 載入、中途插話），快速分級。  
  2. **完整見證階段**：對勝出的**主力 1 套＋備援 1 套**逐項實測 2.1 完整矩陣並錄影，標出 ✅、⚠️ 或 ❌。  
- **P1-1 統一入口 `ai`**：  
  - `ai`（預設主力 CLI）、`ai code <cli>`、`ai web`、`ai status`；  
  - 共用 slash command 包（`/test`、`/review`、`/commit`、`/plan`、`/handoff`、`/witness`、`/gpu`、`/model`），讓 5 套 CLI 語意一致。  
- **P1-2 過程可視化與多引擎透傳**：  
  - 確認 `fast`（vllm-radiance）、`iq3s`（Strata）、`q6`（llama.cpp）三種引擎的 `reasoning_content` 與 `tool_calls` 串流皆能正確透傳到主力 CLI 與 Web UI（必要時以輕量轉譯 Proxy 統一格式）；  
  - 修正看不到思考、工具輸出被截斷或長對話撐爆 prefill 的問題（導入上下文壓縮策略）。  
- **P1-3 Web 對話工作台**：  
  - 依 DR-1 結論選定 `opencode web`、`Open WebUI`、`LibreChat`、`OpenHands` 其中之一或組合；  
  - 支援上傳圖片／音訊／影片／PDF 交由本地 VLM／ASR 處理，並直接對本地 Git repo 下任務（與 CLI 共享 session 或專案狀態）；  
  - **嚴格只綁 `127.0.0.1`**（不使用 Tailscale，遠端統一走 Discord）。  
- **P1-4 Discord 遠端指揮與 W2 權限隔離**：  
  - Hermes 與 OpenClaw 作為手機遙控入口：派工、即時進度、W2 核准、成果回傳（截圖、錄影摘要、diff）；  
  - 保留 `hermes-gateway` 原有 `justin` 身分（避免破壞既有受信任技能與專案讀寫），改將 **W2 核准狀態驗證與收據簽發器** 獨立為 root／專用系統服務，寫入 `/var/lib/agent-guard/` 以防 agent 偽造；  
  - 實作「任務授權卡」流程（見 3.2）。  
- **P1-5 Agent↔Agent 與複雜專案實戰**：  
  - **控制面與展示面分離**：Orchestrator agent 優先透過結構化協議（無頭 JSON／`opencode serve` API／ACP）驅動 worker CLI，並將即時輸出同步串流到 `tmux` 視窗讓 Justin 親眼見證；僅在無 API 的互動情境才退回 PTY／`tmux send-keys`。  
  - 實戰題（每題皆須親眼見證）：  
    1. 從零做一個有測試的完整 2D 網頁遊戲；  
    2. 在 Godot 做一個 3D 小遊戲並通過 `godot_test`；  
    3. 修改既有大型專案（例如 H3 Studio 的一個真實 issue）；  
    4. 多 agent 分工（規劃、實作、審查）完成一個實用工具。

### 2.3 誠實面對的限制

- **本地模型的能力是天花板。** 即使 `fast` 達 \~95.7 tok/s、`q6` 達 \~40 tok/s，27B 級模型在超複雜多檔重構上的成功率仍可能低於付費雲端模型。  
- **對策**：規劃者（`q6`）與執行者（`fast`）分工；長 context 任務改用 `iq3s`（262K）；未來 M16 新模型評估；三振之後自動交棒給 Claude Code；每題公開真實成功率與耗時，不美化。

---

## 3\. 支柱二：完整自主操作

### 3.1 能力分層

1. **感知**：AT-SPI 無障礙樹（快、準，但看不到畫布、遊戲、部分 Electron app）＋**本地 GUI grounding VLM**＋OCR。三者融合，並加入 **KDE 1.7x 小數縮放座標校正層**（統一物理截圖像素、AT-SPI 邏輯座標與 Portal 輸入座標）。  
2. **動作**：portal 原始鍵鼠、`realclip` 繁中輸入、AT-SPI 動作；遊戲依類型分軌處理（見 3.4）。  
3. **規劃與記憶**：任務分解、失敗重試、**技能庫**（成功過的操作流程存成可重用 skill，Voyager 式，複用既有 `~/.agents/skills/` 與 LanceDB RAG）。  
4. **外觀一致**：沙盒虛擬桌面以唯讀方式套用 Justin 的 `kdeglobals`、字型、1.7x 縮放、色彩主題、游標、Kate 主題；實體軌道絕不修改任何外觀設定（`theme_guard` 擴大至全部 KDE 設定）。驗收方式為兩端截圖並排比對與點擊座標實測。

### 3.2 授權模式（承接 C3）

- 預設 agent 自主執行；只有付款、金融、帳密需要 W2；信用卡號／CVV 與密碼管理器永遠硬擋。  
- 「任務授權卡」：從 Discord 派出的長任務先送一張英文卡說明範圍與時間，Justin 按一次即整段放行（L3 仍逐次核准）。

### 3.3 App 覆蓋矩陣（每類至少 2 個真實任務，虛擬和實體各驗一次）

| 類別 | 例子 |
| :---- | :---- |
| 瀏覽器（已登入） | Brave：Google Docs／Drive 整理、表單填寫、資料蒐集成表格 |
| 檔案與系統 | Dolphin 大量整理、系統設定調整、套件安裝（`asudo`）、服務管理 |
| 文書 | LibreOffice 文件、試算表、簡報；PDF 處理 |
| 開發 | VS Code 或 Kate＋終端機、git GUI、瀏覽器 DevTools |
| 創作 GUI | Blender GUI、Godot 編輯器、ComfyUI 網頁介面、影片剪輯軟體 |
| 通訊 | Discord 桌面版（讀、整理；代發訊息列入活動摘要） |
| 遊戲 | agent 自己寫的 2D／3D 遊戲、開源遊戲 |
| 跨 app 長任務 | 網頁找素材 → 下載整理 → Blender 建模 → 渲染 → FFmpeg QC → 上傳雲端資料夾 |

### 3.4 階段

- **P2-0 外觀一致與 1.7x 座標校正**（見 3.1 第 4 點，並實測物理截圖點擊換算精度）。  
- **P2-1 感知升級**：先實測既有 `iq3s`／`Qwen3.8-27B + mmproj` 的 GUI 定位準確率；若不足，再依 DR-2 結論於 RTX 5080 以 `gpu-lease` 短命載入 2B–7B 專用 Grounding VLM，量測 ScreenSpot 類精度與延遲（不常駐搶佔 64GB RAM）。  
- **P2-2 App 覆蓋矩陣實戰**（見證式）。  
- **P2-3 跨 app 長任務**（30～120 分鐘），含失敗自我恢復。  
- **P2-4 遊戲遊玩（分軌實作）**：  
  - **回合制／慢節奏遊戲**：以 VLM 感知＋RL-1 技能庫直接操作；  
  - **即時動作 2D／3D 遊戲**：在自製遊戲中內建 Agent 友善接口（Pause-and-Think 暫停步進或固定 tick 觀測），或接入 RL-2 小策略網路（30–60 Hz）；記錄通關率、分數與步數。  
- **P2-5 手機遠端代理**：從 Discord 下指令 → 任務授權卡 → 實體或虛擬桌面執行 → 回傳錄影摘要與成果。

---

## 4\. RL／自我進化支線（由 Gemini 統籌研究與規劃，Claude Code 實作並定期回報）

### 4.1 分層可行性路線

- **全量 RL 微調 27B 模型在本機不實際**，改採四層階梯推進：  
  1. **RL-1 不改權重的「學習」（立刻可做，效益最高）**：複用既有 LanceDB RAG 與 `agentskills.io` 技能目錄，累積成功軌跡、失敗反思與由簡到難的課程，讓 agent 每次遊玩後建立攻略庫，立即呈現升級感。  
  2. **RL-2 傳統 RL 小策略網路**：用 Godot RL Agents、Gymnasium／Stable-Baselines3（PPO 等）為特定即時遊戲訓練小網路；在 RTX 5080 夜間以 `gpu-lease BATCH` 跑幾十分鐘至數小時即可看到通關率曲線，適合自動試玩與遊戲 QA。  
  3. **RL-3 小型 VLM 的 RL 微調（GRPO＋LoRA）**：原則上**延後至第三張卡 RTX 3090（24GB）到位後啟動**；僅在 DR-3 證實 R9700（AMD RDNA 4 / `gfx1201`）的 ROCm 訓練生態已穩定可用時，才提前做小規模實驗。  
  4. **RL-4 接回主線**：將技能庫與策略模型接回支柱二，於 Phase D bench 量化提升幅度。  
- **防獎勵駭客**：當「Agent 寫遊戲 → Agent 玩遊戲」閉環運作時，評分器與關卡基準由宿主端 root 保護區（承接 `agent-gate`）把關，防止 agent 透過降低遊戲難度來刷高通關率。

### 4.2 RL 支線里程碑

`RL-0`（環境接口與不可變評分 harness）→ `RL-1`（技能庫、反思與課程）→ `RL-2`（PPO 試玩）→ `RL-3`（小型 VLM GRPO，待 3090 或 ROCm 確認）→ `RL-4`（回饋主線）。

---

## 5\. 驗收主幹：Phase D bench 擴充

- 保留原本的 L1–L5 潔淨室評分，評分腳本置於 root 保護區，agent 無法觸碰。  
- 擴充題庫：P1 題（CLI／Web／Discord 真實專案）、P2 題（App 覆蓋矩陣與跨 app 長任務）、遊戲題（通關率）。  
- 桌面與創作類任務的評分直接檢查 job 目錄與真實產出，不只看 `agent-gate`。  
- 正式通過條件：`pass^3`（連續 3 次一致）**加上** Justin 親眼見證簽核。

---

## 6\. 風險與緩解

1. **本地模型能力上限**：見 2.3（多引擎分工＋三振交棒）。  
2. **Prompt injection**：在 C3 全開下，網頁內容可能誘導 agent；防線為 root 煞車、硬擋清單、自動備份、垃圾桶、append-only／journald 稽核與 `agent-kill`。  
3. **W2 核准憑證同 UID 風險**：保留 `hermes-gateway` 原有權限，將 W2 核准驗證與收據簽發器獨立成 root／專用系統服務（列入 P1-4）。  
4. **GPU 與 64GB RAM 爭用**：GUI Grounding VLM、RL 訓練、H3、LLM 一律靠 `gpu-lease` 排程與短命載入，第三張 RTX 3090 到位後重新分工。

---

## 7\. 分工與流程

1. 本 `v1.1` 檔同步至 GitHub、Google Drive（`ai-workstation/docs/`）與 Claude 網頁版。  
2. Justin 開啟三個獨立 Gemini Deep Research 對話，依序執行第 8 節的強化版 **DR-1、DR-2、DR-3**（各對話僅上傳精簡現況檔 `CURRENT_STATE.md`、`M17_Local_Agent全能化計畫_v1_2026-12.md` 及對應 Phase 結案檔）。  
3. 三份報告匯出 Google Docs 存入 `ai-workstation/docs/`（自動雙向同步為本地 `.md`＋GitHub）並引入本專案 Notebook，執行 **G-final** 整合成 **《M17 計畫 v2》**。  
4. Justin 將 `v2` 回傳 Claude 網頁版做最終定案並產出首份指令，由 Claude Code 依序推進 `P2-0` → `P1-0` → …；RL 支線由 Gemini 統籌規劃、Claude Code 實作並定期向 Claude 回報。

---

