# M17：Local Agent 全能化計畫 v1（Claude 草案，2026-12-11）

> 用途：交給 Gemini 審查與 Deep Research，回傳後由 Claude 做最終定案，再交給 Claude Code 動工。 定位：主專案 04 號對話「Phase A→D」的強化版。Phase A–C 已打好安全與工具底座，M17 的目標是讓 Justin **親眼看到** local agent 真的好用，而且真的能代替他操作電腦。

---

## 0\. 為什麼要開新里程碑：現況盤點

### 已經完成的（底座）

- **5 套 CLI**：opencode（server 4096＋web）、pi-local、omp-local、hermes-local、claude-local，全部接上本地 `ai-llm`（Qwen3.8 系列）。  
- **反作弊閘門**：agent-gate、worktree 隔離、三振交棒。  
- **MCP 閘道** `127.0.0.1:8770` 的工具組：knowledge、web、web-read、create（Blender＋FFmpeg QC）、game（Godot）、desktop（沙盒虛擬 KWin＋iGPU 截圖）、real（實體桌面 Action Gateway）。  
- **C3 代理人模式**：安全核心（STOP、政策、稽核、asudo、sudoers）由 root 鎖定。agent 可以自主執行 sudo。L3 只剩付款、金融與帳密；卡號、CVV 和密碼管理器永遠硬擋。agent-kill 0.6 秒內生效。

### Justin 指出、而且確實還沒做到的（M17 要補）

1. **互動式 CLI 從來沒有被「當成產品」驗收過。** 目前都是 `code-run` 以非互動模式跑任務、gate 判 PASS。Justin 從沒親眼看過這些情境：在 console 打一個關鍵字進入 TUI、使用 slash command、管理 MCP、看到模型的思考過程與工具呼叫、中途插話修正方向，最後完成一個複雜專案。  
2. **網頁版沒有被驗收。** opencode web 已經在跑，但沒有測過「上傳圖片、音訊、影片、PDF → 對話 → 改本地專案」的完整流程。  
3. **自主操作只示範過很淺的動作**：在 kate 打字、在 konsole 執行 df、在 Dolphin 分類檔案。複雜、跨 app、需要看圖判斷的任務，以及玩遊戲，完全沒有展示。  
4. **外觀不一致。** 虛擬桌面沙盒用的是全新的 HOME，所以是 KDE 預設的 Breeze Light、100% 縮放、預設字型；Justin 的實體桌面是深色、縮放 1.7。實體軌道也曾把 Kate 的主題改成 Light（已加 theme\_guard）。agent 看到的畫面和 Justin 平常用的不一樣，這會讓它學到錯誤的操作，也讓見證的人看不出它是在操作「我的電腦」。  
5. **Hermes、OpenClaw 和 Discord bot 還沒有被整合成「遠端指揮入口」。**

---

## 1\. 總目標與完成定義（Definition of Done）

### 支柱一：互動式 Local Agent

在 console（TUI）、網頁、Discord 三個入口都能做到以下幾件事：

- 下自然語言指令、slash command、@檔案；上傳多媒體。  
- 清楚看到模型的思考過程、工具呼叫、diff 和進度。  
- 中途插話、核准或拒絕、回到上一個檢查點（rewind）。  
- 完成**複雜**專案（多檔案、多步驟、有測試）。

另外要支援兩種操作方式：

- **人類驅動**：Justin 手動下指令。  
- **Agent 驅動**：一個 agent 在另一個 agent 的 CLI 裡下指令、讀回覆、再追問，兩邊都由模型自主完成。

### 支柱二：完整自主操作

在虛擬和實體桌面，agent 都能代替 Justin 完成他電腦上各類 app 的真實任務：

- 滑鼠、鍵盤、看圖判斷、跨 app 串接、長時間任務；  
- 執行並遊玩 agent 自己寫出來的 2D／3D 遊戲；  
- 畫面外觀和 Justin 的實體桌面完全一致。

### RL 支線

agent 在自己或其他模型做的遊戲與任務環境裡反覆練習，表現可以量化提升，像玩家升級一樣。

### 親眼見證協議（每一項驗收都適用）

- **CLI 任務**：在 tmux 共享 session 執行，Justin 可以即時 `tmux attach` 觀看，同時用 asciinema 錄影。  
- **桌面任務**：螢幕錄影（KDE 原生錄影或 OBS／wf-recorder，依研究結果決定），檔案存到 `coding_agent/m17/witness/`。  
- **每項都附見證單**：任務、輸入、完成標準、錄影路徑、結果。最後一欄由 Justin 簽核（OK 或 NG＋原因）。  
- **只有 Justin 簽核 OK 才算通過。** gate PASS 和自動評分只是前置條件。

---

## 2\. 支柱一：互動式 Agent

### 2.1 功能對標矩陣（以 Claude Code、Codex CLI 為基準；最新功能清單由 Deep Research 補齊）

| 類別 | 必備功能 |
| :---- | :---- |
| 互動 | 串流輸出、可以中途插話或中斷、多輪對話、session 續接與歷史、/compact 壓縮 |
| 可視化 | 思考內容（reasoning）、工具呼叫與結果、檔案 diff、todo／計畫清單、token 與 context 用量 |
| 指令 | 內建 slash command（/help、/model、/mcp、/clear、/compact、/review、/init…）、**自訂 slash command**（從檔案載入，5 套 CLI 共用一套）、@檔案、\!shell |
| 權限 | plan 模式、逐步核准、自動模式；與 C3 的 asudo 和 W2 一致 |
| 擴充 | MCP 管理、hooks、skills、subagent／平行任務、AGENTS.md 記憶 |
| 安全網 | 檢查點與 rewind、git 整合（分支、commit、PR 描述） |
| 多模態 | 貼圖、附圖、PDF；音訊走本地 ASR、影片走關鍵幀加 VLM |
| 無頭 | `-p` 非互動、JSON 輸出（給 Agent↔Agent 和評分腳本用） |

### 2.2 階段

- **P1-0 能力實測（見證式，不寫盤點報告）**：5 套 CLI × 矩陣每一項，**實際操作一次並錄影**，標出 ✅、⚠️ 或 ❌。產出的是一張矩陣表和一批錄影，不是文件。  
- **P1-1 統一入口 `ai`**：  
  - `ai`（預設 CLI）、`ai code <cli>`、`ai web`、`ai status`；  
  - 共用的 slash command 包，例如 /test、/review、/commit、/plan、/handoff、/witness、/gpu、/model，讓 5 套 CLI 在語意上一致；  
  - 推薦一套主力 CLI（依 P1-0 結果和 Deep Research），其他當備援。  
- **P1-2 過程可視化**：  
  - 確認 llama.cpp 的 reasoning\_content、tool\_calls 正確透傳到每一套 CLI 和 web；  
  - 修正看不到思考、工具輸出被截斷這類問題。  
- **P1-3 Web 對話工作台**：  
  - 依研究結果選定 opencode web、Open WebUI、LibreChat、OpenHands 等其中一個，或組合使用；  
  - 能上傳多媒體，透過本地 VLM、ASR 管線理解內容，並能對本地專案下任務（和 CLI 同一個 session 或專案）；  
  - 只綁 127.0.0.1，需要時再加 Tailscale。  
- **P1-4 Discord 遠端指揮**：  
  - Hermes 和 OpenClaw 作為手機入口：派工、即時進度、W2 核准、成果回傳（截圖、影片、diff 摘要）；  
  - 「任務授權卡」流程（見 3.2）。  
- **P1-5 Agent↔Agent 與複雜專案實戰**：  
  - Orchestrator agent 透過 tmux 操作 worker CLI，就像人在打字一樣；也可以走無頭派工。  
  - 實戰題（每題都要見證）：  
    1. 從零做一個有測試的完整 2D 網頁遊戲；  
    2. 在 Godot 做一個 3D 小遊戲並通過 godot\_test；  
    3. 修改既有大型專案（例如 H3 Studio 的一個真實 issue）；  
    4. 多 agent 分工（規劃、實作、審查）完成一個工具。

### 2.3 誠實面對的限制

- **本地模型的能力是天花板。** Qwen3.8-27B 約 43 tok/s，複雜專案的成功率可能遠低於 Claude。  
- **對策**：  
  - 規劃者與執行者分工；  
  - 長 context 任務改用 Flash-Next 262K；  
  - M16 新模型評估；  
  - 三振之後交棒給 Claude Code；  
  - 每題都公布真實成功率與耗時，不美化。

---

## 3\. 支柱二：完整自主操作

### 3.1 能力分層

1. **感知**：AT-SPI 無障礙樹（快、準，但看不到畫布、遊戲、部分 Electron app）＋**本地 GUI grounding VLM**（看截圖點座標，候選模型由 Deep Research 決定）＋OCR。三者融合使用。  
2. **動作**：portal 原始鍵鼠、realclip 繁中輸入、AT-SPI 動作；遊戲需要的**即時控制迴圈**（低延遲連續輸入）。  
3. **規劃與記憶**：任務分解、失敗重試、**技能庫**（成功過的操作流程存成可重用的 skill，Voyager 式）。  
4. **外觀一致**：沙盒虛擬桌面以唯讀方式套用 Justin 的 kdeglobals、字型、縮放、色彩主題、游標、Kate 主題；實體軌道絕不修改任何外觀設定（theme\_guard 擴大到全部 KDE 設定）。驗收方式是把兩邊的截圖並排比對。

### 3.2 授權模式（承接 C3）

- 預設 agent 自主執行；只有付款、金融、帳密需要 W2；硬擋清單不變。  
- 「任務授權卡」：從 Discord 派出的長任務，先送一張英文卡，說明範圍與時間；Justin 按一次就整段放行（L3 不在放行範圍內）。

### 3.3 App 覆蓋矩陣（每類至少 2 個真實任務，虛擬和實體各驗一次）

| 類別 | 例子 |
| :---- | :---- |
| 瀏覽器（已登入） | Brave：Google Docs／Drive 整理、表單填寫、資料蒐集成表格 |
| 檔案與系統 | Dolphin 大量整理、系統設定調整、套件安裝（asudo）、服務管理 |
| 文書 | LibreOffice 文件、試算表、簡報；PDF 處理 |
| 開發 | VS Code 或 Kate＋終端機、git GUI、瀏覽器 DevTools |
| 創作 GUI | Blender GUI、Godot 編輯器、ComfyUI 網頁介面、影片剪輯軟體 |
| 通訊 | Discord 桌面版（讀、整理；代發訊息列入活動摘要） |
| 遊戲 | agent 自己寫的 2D／3D 遊戲、簡單商業或開源遊戲 |
| 跨 app 長任務 | 網頁找素材 → 下載整理 → Blender 建模 → 渲染 → FFmpeg QC → 上傳到雲端資料夾 |

### 3.4 階段

- **P2-0 外觀一致與基礎修正**（見 3.1 第 4 點）。  
- **P2-1 感知升級**：部署 GUI grounding VLM（在 gpu-lease 下使用 5080 或 R9700），量測 ScreenSpot 類精度與延遲。  
- **P2-2 App 覆蓋矩陣實戰**（見證式）。  
- **P2-3 跨 app 長任務**（30～120 分鐘），包含失敗自我恢復。  
- **P2-4 遊戲遊玩**：agent 啟動並遊玩 agent 寫出來的遊戲，記錄通關率、分數、步數；這也是 RL 支線的環境。  
- **P2-5 手機遠端代理**：從 Discord 下指令 → 任務授權卡 → 實體或虛擬桌面執行 → 回傳錄影與成果。

---

## 4\. RL／自我進化支線（建議在 Gemini 進行研究與實作規劃，定期回報）

### 4.1 Claude 的可行性分析

- **全量 RL 微調 27B 模型在這台機器上不實際。** VRAM、時間和 ROCm 訓練生態都是限制。所以要分層、先做最划算的：  
  1. **RL-1 不改權重的「學習」（立刻可做，效益最高）**：技能庫、反思紀錄、課程式出題（由簡到難）、把成功軌跡寫進 RAG。agent 每玩一次就累積攻略，下一次表現更好。這已經足以呈現「升級感」。  
  2. **RL-2 傳統 RL 小策略網路**：用 Godot RL Agents、Gymnasium／Stable-Baselines3（PPO 等）為**特定遊戲**訓練小模型。在 5080 上幾分鐘到幾小時就能看到通關率曲線，適合自動試玩與遊戲 QA。  
  3. **RL-3 VLM／LLM 的 RL 微調**：用 GRPO＋LoRA（TRL、Unsloth、verl 等）訓練**小型** VLM（例如 3B～9B 級），獎勵來自可驗證的結果（通關、分數、測試通過）。這是實驗性質，建議等第三張卡 RTX 3090 到位、或研究確認 R9700 的 ROCm 訓練可行後再做。  
  4. **RL-4 接回主線**：把練出來的技能或模型接回支柱二，在 Phase D bench 量化提升幅度。  
- **環境來源**：agent 自己寫的網頁和 Godot 遊戲（P1-5、P2-4 的產出）、OSWorld／BrowserGym 類桌面任務、開源遊戲。  
- **指標**：通關率、平均分數、步數或時間、跨關卡泛化、pass^k 一致性。  
- **資源協調**：訓練一律走 gpu-lease BATCH，不和 H3、LLM 搶資源；長時間訓練排在夜間。

### 4.2 RL 支線的里程碑

RL-0（環境與評分 harness）→ RL-1（技能庫與課程）→ RL-2（PPO 試玩）→ RL-3（小型 VLM GRPO，視硬體而定）→ RL-4（回饋主線）。

---

## 5\. 驗收主幹：Phase D bench 擴充

- 原本的 L1–L5 潔淨室評分保留，評分腳本放在 root 區，agent 碰不到。  
- 擴充題庫：  
  - **P1 題**：CLI、web、Discord 各入口的真實專案；  
  - **P2 題**：App 覆蓋矩陣和跨 app 長任務；  
  - **遊戲題**：通關率。  
- 桌面和創作類任務的評分直接檢查 job 目錄與實際成果，不只看 gate。  
- 正式通過的條件：pass^3（連續 3 次一致）**加上** Justin 見證簽核。

---

## 6\. 風險

1. **本地模型能力上限**：見 2.3。  
2. **Prompt injection**：在 C3 全開的情況下，網頁內容可能誘導 agent。防線是 root 煞車、硬擋清單、自動備份、垃圾桶、稽核和 agent-kill。  
3. **Hermes 的 Discord bot token 和 agent 同一個 uid**：agent 理論上可以偽造 W2 卡片狀態。對策是讓 Hermes gateway 改用獨立系統使用者執行（列入 P1-4）。  
4. **GPU 爭用**：GUI grounding VLM、RL 訓練、H3、LLM 四者都要靠 gpu-lease 排程；第三張卡到位後重新分工。

---

## 7\. 分工與流程

1. Justin 把本文件和第 8 節的提示詞交給 Gemini。  
2. Gemini 先用 **G0** 審查計畫，再執行 **DR-1、DR-2、DR-3** 三份 Deep Research。  
3. Gemini 用 **G-final** 把研究結果整合成計畫 v2，並附上修改理由。  
4. Justin 把 v2 回傳給 Claude，由 Claude 做最終定案，產出第一個執行指令。  
5. Claude Code 依序執行 P2-0 → P1-0 → …（兩條支柱可以交錯進行）；RL 支線在 Gemini 規劃，Claude Code 實作，定期向 Claude 回報。

---

## 8\. 給 Gemini 的提示詞

### G0：計畫審查（先做）

```
你是我的 AI 工作站架構審查者。附件是 Claude 草擬的「M17：Local Agent 全能化計畫 v1」，背景是我的 Ubuntu 工作站（Ryzen 9 9950X、64GB、R9700 32GB 跑本地 LLM、RTX 5080 16GB 跑影音與 3D、未來加 RTX 3090；KDE Plasma 6 Wayland；本地模型 Qwen3.8 系列透過 llama.cpp 提供 OpenAI 相容 API；已有 opencode、pi、oh-my-pi、hermes、claude-code 等 CLI，以及 MCP 閘道、agent-gate、root 鎖定的安全核心）。

請你：
1. 逐節指出計畫的盲點、順序問題、過度設計或遺漏（特別是「我要能像用 Claude Code／Codex 一樣使用本地 agent」和「agent 要能完全代替我操作虛擬與實體電腦、包括玩遊戲」這兩個目標）。
2. 對每個問題給具體修改建議，不要空泛。
3. 列出你認為 DR-1／DR-2／DR-3 還應該加問的問題。
4. 用表格輸出：問題｜嚴重度（高中低）｜建議修改｜理由。
暫時不要改寫整份計畫，等 Deep Research 完成後再整合。
```

### DR-1：互動式本地 Coding Agent 與多入口工作台

```
請做最大量的 Deep Research（以 2026 年 12 月為準，所有工具與版本都要查證日期並附來源），主題：讓本地模型驅動的 coding agent 在功能與體驗上對標 Claude Code 與 OpenAI Codex（CLI、IDE、Web、雲端任務）。

我的環境：Ubuntu、KDE Plasma 6 Wayland；本地 LLM 為 Qwen3.8-27B（Q6_K 與高速版）與 Qwen3.8-Flash-Next（262K context），llama.cpp OpenAI 相容 API，約 40 tok/s；已安裝 opencode（server＋web）、pi coding agent、oh-my-pi、hermes-agent（含 Discord gateway）、OpenClaw、claude-code（指向本地端點）。

請研究並輸出：
1. Claude Code 與 Codex 目前完整功能清單（TUI 互動、slash command 與自訂指令、hooks、subagents、plan mode、checkpoint／rewind、MCP、skills、記憶檔、headless／JSON 模式、多模態輸入、web 與雲端任務、PR 整合、權限模式），做成功能矩陣。
2. 開源或可本地運行的對應方案（例如 opencode、Aider、OpenHands、Goose、Gemini CLI 的本地化用法、Crush、Cline／Roo 類、Open WebUI、LibreChat、Continue 等，請自行擴充並查證最新狀態），逐項比對上述矩陣、對本地 OpenAI 相容端點與 Qwen 系列 tool calling 的相容性、reasoning 內容顯示能力、授權與維護活躍度。
3. 本地模型做 agentic coding 的實測數據與最佳化技巧（tool calling 格式、reasoning 透傳、context 管理、提示詞、規劃者／執行者分工、多模型路由），以及 Terminal-Bench、SWE-bench 類評測在本地模型上的表現。
4. Web 對話工作台：哪些方案能上傳圖片／音訊／影片／PDF 並交給本地 VLM／ASR，同時能對本地 repo 下任務、與 CLI 共用 session。
5. Agent 驅動 Agent：讓一個 agent 透過 tmux／PTY 操作另一個互動式 CLI、或透過 ACP／A2A／headless 協定派工的成熟做法與工具。
6. Discord 作為遠端指揮入口的最佳實踐（任務派工、進度串流、按鈕核准、成果回傳），以及 Hermes-agent 與 OpenClaw 的最新能力與限制。
7. 「讓使用者親眼見證」的錄製與觀看方式（tmux 共享、asciinema、web 回放）。
最後給出：推薦主力組合（含理由）、備援方案、需要避開的坑、建議的導入順序。所有結論附來源連結。
```

### DR-2：Linux 桌面完整自主操作（虛擬＋實體）

```
請做最大量的 Deep Research（2026 年 12 月為準，附來源與日期），主題：讓本地 AI agent 在 Linux KDE Plasma 6 Wayland 上完整代替人類操作電腦，包括虛擬桌面（沙盒內 kwin_wayland --virtual）與實體桌面。

我的現況：已用 kwin-mcp（沙盒內）、@avifen/computer-use-linux 與 AT-SPI、RemoteDesktop portal 原始鍵鼠、自製 Wayland data-control 剪貼簿工具（不污染 Klipper）、root 鎖定的安全閘道（付款／帳密需人工核准）。硬體：R9700 32GB、RTX 5080 16GB（以租約排程共用）、iGPU 可供沙盒合成。目前只示範過文字編輯、終端機、檔案管理等簡單任務；虛擬桌面外觀（主題、字型、縮放）與我的實體桌面不同。

請研究並輸出：
1. 2026 年最強的 computer-use／GUI agent 方法與模型（GUI grounding VLM、端到端 computer-use 模型、規劃＋grounding 雙模型架構等），以 OSWorld、ScreenSpot-Pro、WindowsAgentArena、AndroidWorld 等評測比較，並標出哪些能在我的 GPU 上本地運行（量化後 VRAM、延遲）。
2. 開源 computer-use 框架（例如 Agent S 系列、UI-TARS 相關、OpenCUA、Cua、OS-Copilot 等，請自行擴充查證）在 Linux／Wayland／KDE 的可用性與整合方式。
3. 感知融合：AT-SPI＋截圖 VLM＋OCR 的最佳實踐；處理畫布、遊戲、Electron、網頁的策略。
4. 應用覆蓋：瀏覽器（已登入帳號）、檔案與系統設定、LibreOffice、VS Code、Blender GUI、Godot 編輯器、ComfyUI 網頁、影片剪輯、Discord 桌面、遊戲——各類別的已知可行做法與坑。
5. 長任務可靠度：任務分解、失敗恢復、技能庫／流程記憶、自我驗證。
6. 即時控制：讓 agent 玩即時遊戲需要的低延遲感知－動作迴圈設計。
7. 虛擬桌面與實體桌面外觀完全一致的做法（KDE 設定、字型、縮放、色彩方案在隔離 HOME 中套用）。
8. 安全：prompt injection 防禦、權限分級、稽核的最新做法。
最後給出：推薦架構、本地模型選擇、導入順序、驗收任務清單建議。所有結論附來源。
```

### DR-3：AI 遊玩與測試遊戲、強化學習與自我進化

```
請做最大量的 Deep Research（2026 年 12 月為準，附來源與日期），主題：讓本地 AI agent 自主遊玩、測試、通關由 AI 自己或其他模型開發的 2D 網頁遊戲與 3D（Godot 4.x）遊戲，並透過強化學習或其他方式讓表現持續提升（像玩家升級）。

硬體：R9700 32GB（ROCm）、RTX 5080 16GB（CUDA）、未來 RTX 3090 24GB；64GB RAM；GPU 需與影片生成與本地 LLM 共用（有租約排程）。

請研究並輸出：
1. LLM／VLM 遊戲 agent 的代表研究與系統（例如 Voyager、Cradle、SIMA 系列、各類 game agent benchmark，請自行擴充並查證最新進展），它們的架構、技能庫、記憶、反思機制。
2. 不更新權重的自我進化方法（技能庫、反思、課程學習、軌跡 RAG）的實際效果與實作方式。
3. 傳統 RL 用於自動試玩與遊戲 QA：Godot RL Agents、Unity ML-Agents、Gymnasium／Stable-Baselines3／CleanRL 等的現況，與 Godot 4 整合、網頁遊戲（Playwright）包成 Gym 環境的做法。
4. 對 LLM／VLM 做 RL 微調（GRPO、RLVR、PPO＋LoRA 等；TRL、verl、OpenRLHF、Unsloth 等框架）在消費級／工作站 GPU 上的可行性：可訓練的模型大小、所需 VRAM、時間；ROCm（R9700）上的訓練支援程度；多卡異質（AMD＋NVIDIA）是否可行。
5. 可驗證獎勵設計：通關、分數、測試通過、遊戲狀態讀取（Godot 內建 API、網頁 DOM）。
6. 自動產生遊戲作為訓練環境（agent 寫遊戲 → agent 玩遊戲 → 改進）的研究與風險（獎勵駭客、過擬合單一遊戲）。
7. 建議的分階段路線：先做什麼最划算、何時才值得做權重訓練、量化指標怎麼定。
所有結論附來源，並明確標示哪些在我的硬體上「現在可做／需第三張卡／不建議」。
```

### G-final：整合成 v2（Deep Research 完成後）

```
請把 DR-1、DR-2、DR-3 的結論與你在 G0 的審查意見，整合成「M17 計畫 v2」：
1. 保留 v1 的結構（目標、完成定義、見證協議、支柱一、支柱二、RL 支線、驗收主幹、風險、分工），每一節標出「與 v1 的差異」與理由（附研究來源）。
2. 每個階段寫出：要做什麼、選用的工具／模型（含版本）、在我硬體上的資源需求、驗收任務與完成標準。
3. 給出建議的執行順序與預估時程（以「天」為單位，符合我「幾天內可部署、看得到效果」的原則）。
4. 最後附一張「需要 Claude 最終確認的決策清單」。
```

---

## 9\. C3 遺留項（併入 M17 或先收尾）

- 稽核目錄的檔案系統：Claude Code 回報 `/mnt/c` 是 NTFS、無法 chattr \+a，但專案定義 `/mnt/c` 是原生 ext4。需要先確認；如果是 ext4，就把稽核改成 append-only。  
- c2f\_4d 快捷鍵子項重跑（需要 Justin 輸入一次密碼）。  
- Hermes bot token 與 agent 同 uid（列入 P1-4，改由獨立使用者執行）。  
- Brave 摘要內容未獨立驗證（併入 P2-2）。