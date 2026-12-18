# **03｜AI 工作站未來構想池（Backlog）與 Spoke 演進評估**

* **建立日期**：2026-12-13｜最後更新：2026-12-16（併入 12-15 Drive 版：I-8 升格為 Spoke I、新增 I-9 與治理文件索引；整併稽核衝突）  
* **文件定位**：中長期構想收納與已拍板切分藍圖（**2026-12-13 Justin 已定案採用方案 B，不打斷當前 Spoke B 3D Factory 主線**）  
* **對齊基準**：`00_工作站最高總則與雙軌架構`、`PRINCIPLES.md` 與 `2026-12-13 ADR-001`（暫停本地 Coding Agent 優先，待 Spoke B 完工與「本地 Agent／Hermes／OpenClaw／Discord Bot 實戰調校」專項結案後恢復）  
* **原始研究與對話封存**：見同層子目錄 `future_backlog_refs/`（收錄完整藍圖文件、互動式 HTML 網頁與原始發想對話）

# **一、九大中長期構想盤點（100% 本地開源、動畫風格導向）**

* **I-1｜2D/3D 動畫影片二創與局部替換**：整隻角色替換、特定景物抽換、局部換臉／換整顆頭（身體背景零重繪），以 MiniMax H3 搭配 SAM 2/3、Crop & Stitch、RVC、LatentSync 組成自動化產線。建議歸屬：**直接併入 Spoke A（H3 Studio）**；3D 動作反推重繪協作 Spoke B。  
    
* **I-2｜角色音色鍛造（大雜燴音檔清洗）**：處理散落各集、短台詞、含 BGM／音效之配角音檔，自動分離、CAM++ 聲紋撈取、重組與少樣本訓練，搭配跨說話人情感遷移補齊演技。建議歸屬：**獨立共用底座（候選新 Spoke：Audio & Music Lab）** 或升級 Hub `voice-intake`。  
    
* **I-3｜零樂理 AI 作詞作曲與完整唱歌／翻唱**：不懂樂理也能用開源模型（ACE-Step 1.5 / YuE2 / DiffRhythm 2）生詞曲導唱，再以 RVC（RMVPE 鎖定音準）完整演唱與 AI Cover 翻唱。建議歸屬：**與 I-2 綁定**（高度共享音訊分離、RVC 權重與混音管線）。  
    
* **I-4｜視訊通話感 2D/3D 動畫虛擬夥伴**：2D（Live2D/Inochi2D）與 3D（VRM/Godot）半身視訊感聊天、獨立記憶與性格、低延遲語音對談、三層表情與肢體動作混合。建議歸屬：**直接併入 Spoke C（Elio Persona）**。  
    
* **I-5｜Discord 全權伺服器管理代理人**：如同個人分身管理 Discord Server（建立頻道、作品策展入庫 LanceDB、公告維護、架構快照備份、權限管理）。建議歸屬：**直接併入 Hub 特權擴充**（`discord-admin-mcp` 掛載至 Hermes 主大腦，強制接入 Workstation W2 Guard）。  
    
* **I-6｜Discord 自主多角色動畫茶水間**：多位不同性格動畫角色於頻道自主互聊、吐嘈、演進關係，支援人類隨時插話與語音廣播劇。建議歸屬：**候選新 Spoke（Discord 多角互動生態）**（見方案 A/B）。  
    
* **I-7｜Discord 多模態互動式 RPG 冒險引擎**：結合 SQLite 確定性狀態機、旁白＋多 NPC 扮演、互動按鈕＋自由行動，並分層結合即時插畫（FLUX 3）、語音（CosyVoice/RVC）、短預演（LTX-2.5）與電影過場（H3）。建議歸屬：**候選新 Spoke**（可與 I-6 合併或獨立，見方案 A/B）。  
    
* **I-8｜原始動畫素材自動化拆解工廠與 2D 動畫風格／原創角色 LoRA 工坊（Media Intake \+ LoRA Studio）**：建立「一魚多吃」原始動畫影片拆解管線（PySceneDetect 切鏡 → Grounding-DINO \+ SAM 2/3 \+ BiRefNet 去背裁切 → 自動打標；同步分流音軌至 Spoke D 洗音撈聲紋、動作至 GVHMR 動捕），並以雙軌 2D LoRA 訓練工坊（SDXL 動畫系 Illustrious XL / NoobAI-XL / Pony Diffusion XL 搭配 WD14 標籤 ＋ 新世代 DiT FLUX.2–3 Klein / Qwen-Image 2.1 搭配 JoyCaption；工具鏈含 LoRA-Dataset-Coach / kohya\_ss / ai-toolkit，嚴守不覆寫既有唯讀保護 LoRA）融合喜愛的動畫畫風並創造原創專屬角色，產出正/背/側多視角設定板直供 Spoke B（生 3D `.glb`/`.vrm`）、Spoke A（H3 整片角色替換）、Spoke C（虛擬夥伴）與 Spoke F（RPG 即時插畫）。建議歸屬：**作為跨 Spoke 上游共用創作底座（或併入 Hub 創作工具組＋專屬 LoRA 工坊模組）**。**【2026-12-15 正式升格為上游獨立子專案 Spoke I｜Media Vault & Anime Intake Studio（`media-intake-studio`）】** 排定於 M18 結案後啟動。片源攝取分雙軌（觀影探索軌：TorBox Standard \$5/月＋Docker AIOStreams＋Nuvio；AI 自動抓檔落地軌：Prowlarr＋Sonarr＋RDTClient＋Warpbox，寫入 `/mnt/backup6tb/media_vault/01_raw_anime/`）。專屬 Web App `127.0.0.1:8792`、專屬 Discord Bot（`#media-intake`）、FastMCP `127.0.0.1:8777`（掛載於 `:8770/mcp/media`）、Docker 4 埠 `3005`（AIOStreams）／`6500`（RDTClient）／`8989`（Sonarr）／`9696`（Prowlarr）。實現「一魚多吃」拆解與雙軌 2D LoRA 工坊，直供 Spoke A/B/C/D/E/F。  
    
* **I-9｜開源 AI Agent／MCP 生態聚合與客製化工作台（納入 M18 擴充戰場）**：盤點並整合 2026 年主流 GitHub 開源 MCP 伺服器與 Agent 工具（Context7、codebase-memory-mcp、Serena、Playwright MCP、Chrome DevTools MCP、GitHub MCP Server、n8n-MCP、MCP Toolbox for Databases、OpenClaw ClawHub 技能與 Hermes Agent 自我學習迴路），二次客製化為本機受控專屬 App 與 FastMCP 模組（統一掛載於 `:8770`，受 W2 Guard／bwrap 沙盒保護）。

# **二、模組化切分方案比較（已定案：方案 B）**

* **【2026-12-13 正式定案】採用「方案 B：極致解耦型」**——未來依序獨立開立 3 個全新子專案：**Spoke D（Audio & Music Lab：大雜燴洗音、角色音色鍛造與零樂理歌唱／翻唱）**、**Spoke E（自主多角色動畫茶水間）**、**Spoke F（多模態互動式 RPG 冒險引擎）**；既有架構併入部分同步定案（I-5 Discord 全權管理代理併入 Hub 特權擴充＋W2 Guard、I-1 動畫二創併入 Spoke A、I-4 視訊通話虛擬夥伴併入 Spoke C）。  
* 同步將第三章共用能力抽離清單明定為 Spoke D / E / F 與 Spoke A / B / C 共用的核心介面契約（特別是 Webhook 框架與統一角色設定卡 Schema v2-ws，避免 E 與 F 重複造輪子）。

既有四個區塊歸屬高度明確：I-5 進 Hub（Hermes＋W2 Guard）、I-1 進 Spoke A（H3 Studio）、I-4 進 Spoke C（Elio Persona），且 I-2 ＋ I-3 高度耦合、強烈建議合一（Audio & Music Lab）。I-6 與 I-7 的切分粒度已定案為方案 B（下列方案 A 僅留作比較紀錄，未採用）：

* **方案 A：精簡聚焦型（新增 2 個 Spoke — 未採用）**  
  * **新 Spoke 1（Audio & Music Lab）**：統包 I-2 ＋ I-3，對外提供標準化音訊／語音／歌唱 MCP API，供 Spoke A、C 與 Discord 生態共用。  
  * **新 Spoke 2（Discord Multi-Agent Playspace）**：合併 I-6（自主茶水間）與 I-7（多模態 RPG），共用同一套 Discord Webhook 多角色偽裝引擎、統一角色設定卡、發言權仲裁器與 LanceDB/Graphiti 記憶底座，僅在上層切換「茶水間模式」與「SQLite 規則 RPG 模式」。  
  * 優點：避免重複維護高度重疊的 Webhook 與記憶專案，降低 Repo、Bot 與上下文碎片化。  
* **方案 B：極致解耦型（新增 3 個 Spoke：D / E / F — 已定案）**  
  * 分別獨立開立 Audio & Music Lab（D）、自主茶水間（E）、多模態 RPG 引擎（F）。  
  * 優點：單一 Repo 職責純粹，RPG 複雜狀態機不影響茶水間穩定；缺點：須額外維護共用 Webhook／角色卡套件與多一組 Repo／Drive／Notebook。

# **三、跨專案共用能力抽離清單**

1. **統一音訊清洗、聲紋與變聲／歌唱服務（Shared Audio Engine）**：將 BS-Roformer 分離、ClearerVoice 降噪、CAM++ 聲紋撈取、GPT-SoVITS/CosyVoice 與 RVC（RMVPE）封裝為共用微服務與 MCP 工具。  
2. **統一多模態角色設定卡契約（Character Card Schema v2-ws）**：單一 JSON/YAML 同時綁定人設、System Prompt、`voice_model_id`、受保護 RVC 路徑、畫風 LoRA、三視圖路徑與 3D `.glb`/`.vrm` 路徑，一張卡貫穿 Spoke A/B/C 與 Discord 生態。  
3. **Discord Webhook 多角色偽裝與防失控仲裁核心**：單一 Bot ＋ Channel Webhook 取代多 Bot Token 與外部 Tupperbox，內建導演節點（Turn-Taking Director）、無人介入連續發言上限（6–10 句強制休眠冷卻）與 Rate Limit 節流。  
4. **雙層記憶底座（Hub LanceDB ＋ Graphiti）**：公共事件／世界觀 Visual Bible 存 LanceDB；角色私有好感度與跨時間恩怨存 Graphiti。

# **四、底座資源、風格契約與安全風險檢視**

* **風格契約隔離（對齊 `PRINCIPLES.md`）**：既有 `PRINCIPLES.md` 針對 H3 原案鎖定「西方 3D 動畫／Pixar 參照、排除日系動漫」；未來啟動 2D/3D 二次元二創與 Live2D 時，須在對應子專案顯式宣告 `style_profile`（`western_3d` vs `anime_2d_3d`），避免汙染既有 H3 長片預設。  
* **硬體與 `gpu-lease` 排程風險**：R9700 32GB 常駐 `:8080` 承載所有對話／導演／GM 推論；RTX 5080 16GB 嚴格分級排程（`HIGH` 給即時語音與 ComfyUI 類任務、`INTERACTIVE` 給變聲／遮罩、`BATCH` 給 H3 過場與訓練），並維持 64GB DDR5 RAM 重型並發 `<= 2`。未來 RTX 3090 24GB 到位後接管常駐語音鏈，徹底解除搶卡瓶頸。  
* **Discord Administrator 管理 Bot 最高安全紅線**：嚴禁 LLM 無防護直連 Admin 權限。強制三級分權：L0 唯讀與每日快照備份至 `/mnt/backup6tb/discord_backups/`（自動）；L1 公告／策展／建串（自動＋寫入 `#admin-audit-log`）；L2 破壞性操作（刪頻道、改 `@everyone`/Admin 權限、Purge、踢封）強制由 `Workstation W2 Guard` 發起 Diff 卡片並須本人實體按鈕核准。

# **五、推進順位（對齊 Phase 0–4）**

Phase 劃分與 `CURRENT_STATE.md` 相同（2026-12-16 依既有定案順序整併）。

| Phase | 內容 | 狀態 |
| :---- | :---- | :---- |
| **Phase 0** | Spoke B（`3d-factory`）結案（**CLOSED，2026-12-18**，commit `fa2933f`）；磁碟清倉（見 `04`）僅依需要排程 | 已結案 |
| **Phase 1** | **M18｜`agent-autonomy-lab`**（含 I-9）、Hub 特權擴充 `discord-admin-mcp`＋W2 Guard；Hub 底座見 `00` | 進行中 |
| **Phase 2** | **Spoke I（`media-intake-studio`）**（承接 I-8） | M18 結案後 |
| **Phase 3** | **Spoke D（Audio & Music Lab）** → 升級 **Spoke A**（H3 動畫二創）／**Spoke C**（Elio 視訊夥伴） | planned |
| **Phase 4** | **Spoke E**（自主多角色動畫茶水間）→ **Spoke F**（多模態互動式 RPG 冒險引擎） | planned |

# **六、四大前置 Deep Research 調研排程（2026-12-14 規劃）**

| 代號 | 主題 | 對應專案／Spoke | 建議檢索語言與輸出格式 | 狀態 |
| :---- | :---- | :---- | :---- | :---- |
| `DR-M18-Discord` | Discord 全權伺服器管理代理人（`discord-admin-mcp`）、Webhook 多角色自主茶水間與多模態 RPG 狀態機 | Hub Ext \+ Spoke E \+ Spoke F | 英文 Prompt 檢索＋繁體中文輸出 | Planned |
| `DR-LoRA-2026` | 2026 動漫風格融合、原創角色 LoRA 訓練（Illustrious / NoobAI / Pony / FLUX / Qwen-Image）與原始動畫素材拆解工坊 | I-8（跨 Spoke A/B/C/F 上游） | 英文 Prompt 檢索＋繁體中文輸出 | Planned |
| `DR-Audio-Lab` | 動畫大雜燴洗音、CAM++ 聲紋撈取、少樣本角色音色鍛造與零樂理 AI 歌唱／翻唱 | Spoke D（Audio & Music Lab） | 英文 Prompt 檢索＋繁體中文輸出 | Planned |
| `DR-Anime-Video-Companion` | 2D/3D 動畫影片角色替換與局部換頭（Spoke A）暨低延遲視訊通話感 2D/3D 虛擬夥伴（Spoke C） | Spoke A \+ Spoke C | 英文 Prompt 檢索＋繁體中文輸出 | Planned |

# **七、配套治理文件索引（2026-12-15 新增）**

* **`04_全站磁碟盤點清理與長期儲存治理計畫`（`docs/`）**：三磁碟（`/`、`/mnt/c`、`/mnt/backup6tb`）容量稽核、A/B/C 三級清理分級、7 天隔離刪除機制與長期目錄規範。  
* **`01_M18擴充藍圖_開源MCP工具生態與SpokeI片源工作流銜接`**（目前僅見於 Drive `agent-autonomy-lab/docs/`，本機尚未同步）：M18 開源 MCP／App 整合清單與 Spoke I 片源工作流部署規格。