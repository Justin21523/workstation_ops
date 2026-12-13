# **AI Workstation 創作與多模態互動子專案藍圖**

影音二創・角色音色與歌唱・2D/3D 虛擬夥伴・Discord 多 Agent 管理／自主聊天／多模態 RPG 生態系（Hub \+ Spokes 架構參考基準）  
文件版本：v1.0（2026-12-13）｜適用範圍：AI Workstation Hub 與後續各創作／互動子專案 Notebooks 基礎參考

# **一、總體架構對齊：Hub \+ Spokes 與現有 Discord 生態整合**

## **1\. 與主專案底座對齊**

本藍圖所有衍生子專案（Spokes）均嚴格承接「00｜AI 工作站主大腦與底座總控（Hub）」之核心基礎設施，確保計算資源、安全控制與資料流之一致性：

* **核心總控與隔離沙盒：** 以 Hermes 作為全域受信任主大腦，執行跨專案排程與決策；外部或不受信任之 Agent 行為強制置於 OpenClaw（agent \+ bwrap \+ nftables）沙盒環境執行。  
* **高風險權限閘門：** 凡涉及系統變更、檔案刪除、特權通訊等行為，皆必須經由 Workstation W2 Guard 觸發實體確認機制（如 Discord 互動核准按鈕），杜絕提示詞注入與意外破壞。  
* **中央資源排程（gpu-lease）：** 所有子專案全面對接中央三級排程器（HIGH 即時互動搶佔、INTERACTIVE 正常交互佇列、BATCH 離線批次任務），防止顯存（VRAM）溢出（OOM）與並發競爭。  
* **統一推理端點：** 共享主控常駐 LLM 端點（`:8080` 主創作與推演、`:8082` / `:8083` 輔助與特定工具調用）。  
* **統一知識沉澱與模型倉儲：** 透過 LanceDB 與 rag-mcp 集中維護文字、圖像、音訊多模態知識；模型權重全面集中於內容定址倉儲 `/mnt/c/ai_models/_store`，個人 LoRA、RVC 等敏感權重歸類至受保護資產區，以軟連結（Symlink）掛載調用。  
* **雙向同步與版本控管：** 採用 Drive ↔ Git ↔ GitHub 雙向同步機制，各子專案產出之規格書與核心程式碼定期同步至備份與雲端端點。

## **2\. 遵循 2026-12-13 ADR-001 策略原則**

* **主力開發環境延續：** 在 Spoke B（3D Factory）完工與「本地 Coding Agent／本地模型／Hermes／OpenClaw／Discord Bot 實戰調校」專項正式結案前，全面維持 Antigravity / Claude Code 作為主力開發工具，確保架構演進平穩。  
* **標準架構契約地位：** 本藍圖為後續各 Spoke 獨立開立專案目錄、Gemini Notebook 及 GitHub Repository 時之標準規範架構（Contract），所有 API、通訊協定與狀態介面均須完全相容。

## **3\. 現有 Discord Server（NeoJustin215's server）盤點與對應配置**

* **語音頻道（Voice Channels）：**  
  * `General`：一般語音交流。  
  * `ai-voice-chat`：即時語音夥伴（Spoke C）與多角色即時語音茶水間。  
  * `ai-creative-hour`：影音生成、音樂創作共學與實況測試。  
  * `ai-story-room`：RPG 跑團多角色對話與語音旁白即時播報（Spoke F）。  
  * `ai-lounge`：自主角色閒聊廣播劇語音串流（Spoke E）。  
* **文字分類與頻道（Text Categories & Channels）：**  
  * `announcements`：`#rules`、`#announcements`、`#faq`（由 Server Admin Agent 自動化維運與內容審核）。  
  * `ai-creations`：`#ai-media`（作品產出）、`#showcase`（精華策展展廳）、`#creation-discussion`、`#ai-tool-share`、`#ai-prompt-lab`（提示詞庫，同步沉澱至 LanceDB）。  
  * `roleplay`：`#roleplay`（文字與多模態跑團主戰場）、`#character-creation`（角色設定卡提交與生成）、`#roleplay-discussion`。  
  * `chat`：`#welcome`、`#memes`、`#general`、`#daily-ai-prompt`（每日 AI 主題激發）。  
* **現有 Bots 與分工銜接：**  
  * `Hermes`：全域大腦與協調中樞。  
  * `OpenClaw`：外部請求與不受信任腳本執行代理。  
  * `Workstation W2 Guard`：高風險特權卡片簽核發起端。  
  * `Workstation Kimaki`、`Elio Bot`、`Minimax H3 Notifier`：專業服務代理人。  
  * `Tupperbox` 替代路徑：後續由本藍圖規劃之自建 Webhook 多角色偽裝引擎原生接管，突破外掛限制並整合記憶庫。

## **4\. 子專案（Spokes）擴充總表**

| 模組代號 | 專案名稱 | 對應 App / Bot | 核心模型與技術棧 | 與現有系統及其他 Spoke 關聯 |
| :---- | :---- | :---- | :---- | :---- |
| **Hub Ext** | Discord Server Admin Agent | Hermes / W2 Guard | discord.py v2+, 本地 LLM, MCP | 納編 Hermes 特權層，作為全伺服器自動化維運代理人 |
| **Spoke A** | H3 Studio 動畫二創影音替換產線 | H3 Studio App / Minimax H3 Notifier | MiniMax H3 Ref2VA, Wan 2.2, SAM 2/3, MoCha, LatentSync | 接收 Spoke B 3D 骨架，調用 Spoke D 角色聲音進行音畫同步 |
| **Spoke B** | 3D Factory 跨引擎資產與遊戲開發 | 3D Factory Pipeline | Blender 4.5, Godot 4, TRELLIS, SMPL-X, WHAM | 提供 Spoke A 3D 動作重定向，提供 Spoke C/F 3D 模型與場景資產 |
| **Spoke C** | Elio Persona 視訊通話感虛擬夥伴 | Elio Bot / 獨立 WebRTC 前端 | Qwen3-ASR, R9700 LLM, CosyVoice 3, RVC, Live2D/Godot | 整合 Spoke D 音色資產，利用 Hub 記憶庫實現低延遲全雙工陪伴 |
| **Spoke D** | Audio & Music Lab 角色音色與音樂工坊 | Audio Lab CLI / WebUI | BS-Roformer, 3D-Speaker, GPT-SoVITS, RVC, ACE-Step 1.5, YuE2 | 為 Spoke A, C, E, F 提供聲紋提取、語音合成及完整歌唱翻唱 API |
| **Spoke E** | Autonomous Multi-Character Lounge | Discord Webhook 集群 / Hermes | Python Orchestrator, 本地 LLM, LanceDB, Graphiti, Webhook | 消耗 Spoke D 音色庫，在 Discord 打造自主多角色日常吐槽茶水間 |
| **Spoke F** | Multimodal AI RPG Engine | RPG Director Bot / Webhook | Python 狀態機, SQLite, FLUX 3, LTX-2.5, H3 Ref2VA, RVC | 深度整合 Spoke A (影像)、Spoke D (語音) 與 Spoke E (角色多工) 之頂層遊戲 |

# **二、Spoke A 進階模組：2D/3D 動畫影片替換、局部換頭與多模態二創產線**

## **1\. 動畫視覺特性與真人工具失效之本質分析**

現有主流換臉方案（如 InsightFace、RoOP、ReActor）高度依賴寫實人臉 68/106 關鍵點檢測器。在 2D/3D 賽璐珞動畫中，角色具備極端誇張的五官比例、大眼結構、非物理髮型與粗輪廓線，導致 InsightFace 關鍵點識別率趨近於零，或產生嚴重的幾何扭曲。

解決方案必須捨棄傳統幾何貼圖思路，轉向「時空遮罩分割（SAM 2/3）＋ 條件式影片擴散（Conditional Video Diffusion）＋ 專業音畫精修」之端到端產線，在保持鏡頭時空一致性（Temporal Consistency）的同時重構角色表象。

## **2\. 四大動畫影片二創任務與開源模型對照**

* **任務一：整隻角色替換＋保留原動作與台詞**  
  * **MiniMax H3 Ref2VA（首選方案）：** 具備強大之多模態混合參考能力，支援上限 9 張圖像、3 段影片及 3 段音訊（合計 12 個參考檔案）。系統端在前處理階段將目標角色之「正、背、側、45度、表情特寫」自動拼裝為多視角設定板輸入模型，從根本上解決旋轉運鏡時背部特徵崩壞之難題。  
  * **Wan 2.2-Animate（Replacement Mode）：** 結合專用 Relighting LoRA，消除替換角色在複雜光影（如林間斑駁光、強逆光爆炸）下的貼圖漂浮感。  
  * **MoCha（無骨架端到端）：** 針對誇張變形（Squash & Stretch）之 2D 動畫，此類動作無法抽取傳統 OpenPose/DWPose 骨架。MoCha 透過光流與特徵圖引導直接遷移形變，維持原動畫張力。  
* **任務二：特定景物、武器道具與背景抽換**  
  * 使用 SAM 2/3 進行首幀提示點選（Prompt Click），自動雙向追蹤動態 Mask，捕捉高難度遮擋（Occlusion）軌跡。  
  * 結合 Wan 2.1/2.2 VACE 或 H3 Ref2VA 進行局部條件修復（Inpainting），在遮罩範圍內重繪道具或置換背景，嚴格鎖定運鏡透視（Camera Perspective）與視差變化。  
* **任務三：局部換臉（Face Swap）與換整顆頭（Head Swap）**  
  * **完整換頭之必要性：** 動畫角色辨識度 70% 來自獨特髮型與輪廓，單純替換五官（Face Swap）會產生強烈違和感，故必須執行換整顆頭（Head Swap）。  
  * **防漂移機制（Crop & Stitch）：** 嚴禁將整張畫幅丟入全域擴散模型，以避免背景細節產生紋理漂移（Texture Drift）與線條軟化。標準解法為：  
    1. 使用 Face Parsing / SAM 2 鎖定頭部與髮際，於脖子衣領交界處執行半徑 15-25px 的遮罩羽化（Mask Feathering）。  
    2. 透過 Inpaint Crop 將頭部區域動態放大至固定解析度送入 H3 或 Wan VACE。  
    3. 生成完畢後，執行無損色彩匹配（Color Transfer）並縫合貼回（Stitch Back），確保背景與身體像素 100% 零改動。  
  * **極速微動特寫：** 針對正側臉對話特寫，改採 LivePortrait Anime Mode，利用隱式幾何變形場（Implicit Warp Field）即時重定向表情，運算速度極快且線條風格完全不失真。  
* **任務四：3D 動畫工業級無閃爍路線**  
  * 針對 3D 動畫源片，使用 GVHMR 或 WHAM 自原片反推逐幀 SMPL-X 3D 人體動作捕捉骨骼數據。  
  * 將動捕資產匯入 Spoke B（Blender 4.5），直接綁定目標角色骨骼進行動作重定向（Retargeting），以 Cycles/EEVEE-Next 進行三渲二渲染，達到物理級零閃爍標準。

## **3\. 雙軌音畫同步與後製精修**

* **語音轉換與新台詞重構：** 原始音訊經由 UVR5（MDX-Net / BS-Roformer）分離人聲與背景音（BGM/SFX）。若保留原語音情感，直接餵入 RVC（Retrieval-based Voice Conversion）進行音色變換，保留 100% 聲優微小顫音與戲劇爆發力；若置換全新對白，則透過 GPT-SoVITS 或 CosyVoice 3 生成帶目標情感之語音檔。  
* **高精度唇形同步：** 使用 LatentSync 1.6 對替換後的頭部進行 Audio-Visual 唇形重對齊，徹底消除語音與嘴型脫節問題。  
* **線條細節超解析：** 後處理串接 SeedVR2 或 Real-ESRGAN Anime6B，針對賽璐珞輪廓線進行銳化增強與雜訊抑制。

## **4\. 自動化 App 五層管線表**

| 階段層級 | 執行模組 | 核心技術與工具 | 輸出資料與檢驗標準 |
| :---- | :---- | :---- | :---- |
| **L1 前處理切鏡** | FFmpeg \+ PySceneDetect | Adaptive Content Detection, 閾值設定 27.0 | 將影片切分為單鏡頭片段（Scenes），輸出關鍵幀時戳 |
| **L2 空間音軌拆解** | 音訊分離 ＋ 動態時空分割 | UVR5 (BS-Roformer), SAM 2 / Grounding-DINO | 產出無伴奏人聲軌、乾淨 BGM 軌、目標角色精準 Alpha Mask 序列 |
| **L3 參考素材打包** | 自動視角拼接與語義標註 | Pillow 自動化排版, Qwen2.5-VL 審查 | 輸出含正/背/側三視圖及特寫之角色設定板（Canvas 2048x2048） |
| **L4 核心影像生成** | 條件式影片擴散推論 | MiniMax H3 Ref2VA / Wan 2.2 (gpu-lease BATCH) | 生成替換後的 RAW 影格序列，維持每秒 24fps 畫格連貫性 |
| **L5 音畫精修與 QC** | 唇形重合 ＋ 線條增強 ＋ 封裝 | LatentSync 1.6, Real-ESRGAN Anime6B, FFmpeg | 唇形偏移 \< 40ms，輸出最終 MP4，觸發自動畫質評分與通知 |

# **三、Spoke D（新增）：角色音色鍛造廠與零樂理 AI 音樂／翻唱工坊**

## **1\. 散落短台詞「大雜燴音檔」自動化洗音與聲紋撈取管線**

針對動畫配角台詞散落於整季 12 集、混雜槍砲 BGM、戰鬥殘響與多角色重疊之極端狀況，建置三道全自動化過濾流水線：

```
[原始動畫音訊]
       │
       ▼
[第一道：聲學洗淨] ── BS-Roformer (分離人聲) ── FRCRN (降噪) ── De-Reverb ── Apollo (48kHz超解析)
       │
       ▼
[第二道：切分錨定] ── Silero VAD (切成 1.5-8s 片段) ── 3D-Speaker (CAM++ 聲紋比對餘弦 > 0.70)
       │
       ▼
[第三道：重組訓練] ── UTMOS/DNSMOS 評分 ── pyloudnorm (-23 LUFS) ── 碎片合併 ── 課程學習 SFT
```

* **第一道：物理聲學層洗淨**  
  * 使用 `audio-separator` 掛載 `BS-Roformer` 或 `Mel-Band Roformer` 進行人聲與環境音、配樂的極限分離。  
  * 透過 ClearerVoice-Studio（FRCRN / MossFormer2）或 DeepFilterNet3 剔除爆裂破音、雜訊與錄音底噪。  
  * 串接 `UVR-DeEcho-DeReverb` 徹底剝離原始場景之空間反射混響（殘響）。  
  * 經由 Apollo 或 ClearerVoice SR 執行音訊超解析，重建 48kHz 取樣率下受損之高頻齒音與氣音細節。  
* **第二道：時間切分與聲紋特徵撈取**  
  * 採用 Silero VAD 或 FSMN-VAD 執行語音活動偵測，自動於字句間隙切分為 1.5–8 秒之短音訊，首尾強制預留 0.2–0.3 秒緩衝區，杜絕破頭破尾現象。  
  * 提取目標配角 1–2 句具備代表性的乾淨對話作為「錨點特徵（Anchor Voiceprint）」，輸入 3D-Speaker（CAM++ 架構）計算 192 維度 Embedding 餘弦相似度（Cosine Similarity）。自動遍歷全劇切片，凡相似度大於閾值 0.70 者自動撈取歸檔。  
* **第三道：品質篩選、智慧重組與標準化**  
  * **客觀品質評估：** 引入 UTMOS 與 DNSMOS 自動打分，剔除評分低於 3.2 之劣化片段。  
  * **電平統一：** 使用 `pyloudnorm` 執行 EBU R128 標準化，將所有片段統一校正至 \-23 LUFS，避免音量跳動。  
  * **自動標註與碎片重組（Smart Merging）：** 透過 FunASR SenseVoice-Small 自動輸出精確文字標籤與情緒標記（如生氣、抽泣）。針對長度小於 1.5 秒之破碎詞組，依據底噪譜與音高連續性匹配，中間插入 0.3–0.5 秒自然靜音拼合為 4–6 秒之標準訓練句。  
  * **去重與課程學習（Curriculum Learning）：** 自動刪除高重複度之口頭禪以維持音素平衡（Phoneme Balance）；在訓練流程中，優先輸入高純淨度之平穩朗讀句以鎖定音色基底，後續階段逐步混合高動態情感語句以學習聲調韻律。

## **2\. 少樣本訓練與平淡配角的情感補齊策略**

* **素材時長與訓練路徑選型表：**

| 乾淨音檔時長 | 推薦技術方案 | 核心配置與備註 |
| :---- | :---- | :---- |
| **30 秒 – 1 分鐘** | Zero-Shot In-Context Learning | CosyVoice 3 / Qwen3-TTS 提示詞克隆，適合臨時性角色快速調用 |
| **2 分鐘 – 10 分鐘** | Few-Shot 微調 ＋ RVC 輔助 | GPT-SoVITS v4/v5 微調 20-40 Epochs，掛載 RVC 補償音色特徵損失 |
| **15 分鐘以上** | 完整 SFT 深度微調 ＋ 情緒分桶 | 提取音素 Alignment，建立多情感分類資料集，訓練全功能端到端模型 |

* **補齊缺乏激烈情緒之三大核心技法：**  
  * **跨說話人情感遷移（Cross-Speaker Emotion Transfer）：** 凍結 GPT-SoVITS/CosyVoice 之角色特徵編碼器（Speaker Encoder），將其他聲優或開源情感庫（如狂怒、痛哭）之參考音軌輸入情感風格萃取層，使平淡配角具備爆發性表演能力。  
  * **真人演繹／TTS 演技 ＋ RVC 雙階段管道：** 由使用者親自錄製或調用演技強大之公版 TTS 產出帶有精準情緒起伏的語音，再透過訓練好的角色專屬 RVC 模型執行音色變換，完美繼承演技。  
  * **合成資料自舉擴增（Synthetic Data Bootstrapping）：** 利用現有模型生成邊界情緒語音，經 CAM++ 聲紋比對（\> 0.85）與 UTMOS（\> 3.8）雙重檢驗合格後，回流擴充訓練集進行二次迭代。

## **3\. 零樂理 AI 作詞、作曲、編曲與角色完整歌唱產線**

* **TTS 與歌聲合成（SVC）之本質差異：** 語音合成模型（TTS）缺乏對連續音高曲線（Pitch Contour）、樂理拍點（Quantization）與長音延展之物理建模，直接讀歌詞會產生宛如唸經之機械感。標準流程必須拆解為「詞曲導唱生成」與「歌聲音色轉換（SVC）」兩階段。  
* **零樂理創作全自動化流程：**  
  * **結構化詞本產出：** 本地端 R9700 LLM（`:8080`）依據指定主題與情感，生成帶有標準曲式標籤之歌詞結構（包含 `[Intro]`, `[Verse 1]`, `[Pre-Chorus]`, `[Chorus]`, `[Bridge]`, `[Guitar Solo]`, `[Outro]`）。  
  * **一體化音樂大模型接力：**  
    * **ACE-Step 1.5（首推開源基礎）：** 內建旋律規劃器，支援局部重繪（Repaint）與無損音軌延伸，精準控制各段節奏。  
    * **YuE2：** 針對高情感流行演唱、動漫主題曲（J-POP/Rock）具備優良的配器合成能力。  
    * **DiffRhythm 2：** 支援 10 秒內極速推理出試聽旋律（Draft Demo），供創作者快速抽卡挑選最佳主旋律。  
* **商用原曲 AI 翻唱（AI Cover）三階段分離：**  
  1. 輸入原始商業音樂，經由 `BS-Roformer` 抽離純伴奏與主唱音軌。  
  2. 使用 `Mel-Band Roformer Karaoke` 從主唱音軌中精準剔除背景和聲（Backing Vocals），防止後續轉換破音。  
  3. 透過 `UVR-DeEcho-DeReverb` 徹底清洗主唱乾聲，輸出無混響母帶級純人聲音軌。  
* **確保音準精準之四大物理核心機制：**  
  * **RMVPE 基頻硬鎖定：** 採用高精度 RMVPE 演算法以 10ms 為步長精準抓取主唱音高曲線（F0），強行將翻唱模型鎖定在目標音階上。  
  * **ContentVec / HuBERT 語義解耦：** 剔除主唱音色特徵，僅保留音素發音與音長時值資訊。  
  * **微韻律無損遷移：** 原唱的顫音（Vibrato）、假音轉換與換氣氣息完整映射至新音色中。  
  * **FAISS 特徵檢索：** 檢索目標角色音色庫特徵向量，嚴密防止音色跑偏回原唱聲音。  
  * **跨音域調諧：** 針對男女聲跨音域轉換，嚴格執行 Transpose \$\\pm 12\$（整八度移調）以維持和弦根音相容；或利用 Rubber Band 演算法將伴奏與人聲同步半音升降調，確保絕不跑調。

# **四、Spoke C 升級藍圖：視訊通話感 2D/3D 動畫 AI 虛擬夥伴**

## **1\. 低延遲全雙工串流管線架構**

為實現媲美真人視訊通話之無縫陪伴體驗，全鏈路性能指標設定為：首字音訊回覆延遲（Time-To-First-Audio）小於 1.5 秒；使用者插話打斷反應時間（Barge-in Latency）小於 300 毫秒。

```
[使用者語音輸入]
       │
       ▼
[Barge-in 打斷偵測] ── Silero / TEN VAD (<50ms) ───[中斷訊號]───┐
       │                                                         ▼
       ▼                                               [立即中止發音與動作]
[即時語音辨識] ──── SenseVoice-Small / Qwen3-ASR (串流輸出文字＋情緒)
       │
       ▼
[大腦推演決策] ──── 本地 R9700 LLM (:8080)
                     ├─ 短期上下文 ＋ LanceDB/Graphiti 長期記憶
                     └─ 輸出文字串流 ＋ 內嵌控制標籤 [emotion:shy][gesture:look_away]
       │
       ▼
[串流標籤攔截器] ─── 分流文字 ───► [TTS+RVC] ──► 音訊切片串流 ──► [前端播放]
                     │                                            │
                     └─ 分流標籤 ────────────────────────► [WebSocket 控制前端]
```

* **即時打斷（Barge-in）：** 本地音訊輸入流由 TEN VAD 或 Silero VAD 以 20ms 幀長持續監聽。一旦偵測到使用者語音突波，立即向音訊播放緩衝區與渲染管線發送 Cancel 訊號，瞬間靜音並切換為聆聽姿態。  
* **串流辨識與大腦推演：** SenseVoice-Small 進行即時字詞解碼並附帶情感狀態標記；本地端 R9700 LLM（`:8080`）接收輸入，同時從 LanceDB / Graphiti 動態檢索短期對話與長期記憶圖譜。  
* **標籤攔截分流器（Inline Tag Parser）：** LLM 於文字串流中主動輸出演戲指令標籤（如 `[emotion:pout][nod:gentle]`）。標籤攔截器將其即時剝離：文字直接餵入 Qwen3-TTS / CosyVoice 3 進行音訊分片生成，並經由受保護 RVC 進行即時變聲；動作標籤則以極低延遲 WebSocket 封包推送至前端渲染引擎。

## **2\. 三層動作混合架構（3-Layer Motion Blending）**

| 架構層級 | 驅動來源 | 運算機制與技術 | 呈現行為與視覺效果 |
| :---- | :---- | :---- | :---- |
| **第一層：底層生理微動** | 渲染引擎本機常駐時鐘 | 內部程序化噪音（Procedural Perlin Noise） | 待機胸腔起伏呼吸、隨機間隔眨眼、眼球主動凝視鏡頭、頭髮與飾品 Spring Bone 物理擺動 |
| **第二層：中層音訊連動** | TTS 音訊串流資料 | 即時 RMS 能量偵測 ＋ uLipSync / Audio2Face | 精確對齊 A/I/U/E/O 五種母音口型，隨重音強度產生自然微幅下巴開展與節奏性點頭 |
| **第三層：高層語意與肢體** | LLM Inline 標籤 ＋ 狀態機 | Blendshape 形變平滑過渡，EMAGE / DiffuseStyleGesture | 觸發傲嬌別過頭、羞澀低頭、手勢比劃或展現特定動畫剪輯（Animation Clips） |

## **3\. 視訊通話沉浸感合成四要素**

* **構圖規格：** 嚴格採用等效 35–50mm 人像焦段之半身特寫（胸上至頭部），視線與鏡頭齊平，營造真實視訊對視感。  
* **動態環境：** 背景採用動態生活房間（3D 場景或即時著色器），環境光源隨本機真實系統時間產生晨昏、日光、黃昏與夜間檯燈之平滑色溫遞變。  
* **鏡頭虛化（Depth of Field）：** 背景套用微幅高斯景深虛化，強化前景角色之主體分離度與立體感。  
* **視訊動態雜訊：** 在虛擬相機軌跡疊加微弱的低頻 Perlin Noise，模擬手持視訊鏡頭或筆電網路攝影機之微幅呼吸感晃動。

## **4\. 2D vs. 3D 技術路線對照與前後端架構**

| 比較維度 | 2D 路線（Live2D / Inochi2D） | 3D 路線（VRM / Godot 4 / Amica） |
| :---- | :---- | :---- |
| **代表開源框架** | Open-LLM-VTuber, airi, Inochi2D Engine | Godot 4 VRM 運行庫, Unity WebGL, Amica |
| **繪畫與立繪要求** | 需完整拆件圖層（PSD PSD拆分逾 100 層），畫風還原極致 | 需完整 3D 角色建模、三渲二 Shader 與骨骼綁定 |
| **動作自由度** | 限制於平面扭轉角度（Yaw/Pitch 約 \$\\pm 30\$ 度） | 全自由度三維旋轉，支援複雜手勢與全身運鏡 |
| **算力消耗** | 極低（純前端 WebGL / Canvas 2D 即可流暢 60fps） | 中等（需輕量 GPU 著色器支援，消耗少許 VRAM） |
| **整合建議** | 適合日常陪伴、動漫立繪精準復刻 | 適合需手勢互動、動態鏡頭切換之高沉浸場景 |

**前後端分離設計架構：**  
後端以 Python FastAPI 建立全雙工 WebSocket 伺服器，負責維持 LLM 對話狀態、語音轉文字、語音合成與標籤解析；前端可彈性置換為瀏覽器 WebGL（2D Live2D / 3D Three.js）或原生 Godot 4 視窗應用程式，透過統一的 JSON 事件協定即時接收音訊流與動作控制參數。

# **五、Hub 特權擴充：Discord 全權伺服器管理代理人（Server Admin Agent）**

## **1\. 定位與營運價值**

作為伺服器擁有者在 NeoJustin215's server 中的「特權系統管理員分身」，Server Admin Agent 被賦予透過自然語言與自動排程維護整個伺服器運作之權限。管理者無須手動操作 Discord 客戶端複雜之後台介面，即可達成架構部署、內容梳理、安全治理與災難備份。

## **2\. 核心功能清單**

* **頻道與架構動態自動化：** 伴隨新 Spoke 的啟動，自動建立對應的文字／語音／論壇頻道與標準權限模板（如自動設定唯讀公告、特定角色組寫入權限）；定期掃描非活躍討論串（超過 30 天未更新），自動歸檔或轉入歷史記錄。  
* **內容策展與知識庫沉澱：** 全天候監控 `#ai-media` 與 `#ai-prompt-lab` 等創作頻道。凡獲得高讚數或指定表情符號標記之優質作品，自動搬運並格式化排版發布至 `#showcase` 展廳；同步提取圖像生成參數與提示詞，透過 `ai-inbox` 管線寫入 LanceDB 多模態知識庫。  
* **社群治理與公告演進：** 自動維護 `#rules`、`#announcements`、`#faq` 頻道之排版與版本更新；調用本地 LLM 對新加入成員之發言進行異常行為偵測（垃圾訊息防禦、惡意釣魚連結過濾）；自動管理身分組發放及伺服器活動排程（Scheduled Events）。  
* **災難復原快照（Server Backup & Restore）：** 每日或依指令自動將整個伺服器結構（分類、頻道階層、權限覆寫矩陣、身分組定義、置頂訊息、Webhook 清單）序列化為 JSON 快照，儲存於 `/mnt/backup6tb/discord_backups/`，支援伺服器遭受破壞時之一鍵無損重建。

## **3\. 安全紅線與三級分級核准機制**

嚴禁放任 LLM 自主調用具備破壞性之 Discord API。全體管理動作嚴格區分為三級：

```
[管理指令或事件]
       │
       ▼
[操作層級判定]
 ├── L0 (唯讀查詢) ────────── 自動執行 ──► 輸出報表
 ├── L1 (低風險寫入) ──────── 自動執行 ──► 發布變更 ──► 寫入 #admin-audit-log
 └── L2 (高風險破壞性操作) ── 觸發攔截 ──► [W2 Guard 審查]
                                               │
                                 ┌─────────────┴─────────────┐
                                 ▼                           ▼
                           [本人點擊核准]              [逾時或點擊拒絕]
                                 │                           │
                                 ▼                           ▼
                         放行執行並審計存證               中斷操作並示警
```

* **L0 唯讀查詢（完全自動）：** 伺服器活躍度統計、頻道清單盤點、快照匯出。系統無條件自動執行。  
* **L1 低風險寫入（自動執行並存證）：** 發布日常公告、建立新討論串、更新頻道主題（Topic）、添加或移除表情符號。執行後即時將變更細節與觸發源記錄至 `#admin-audit-log`。  
* **L2 高風險破壞性操作（強制人工審批）：** 包含刪除頻道或分類、修改 `@everyone` 或管理員身分組權限、大量刪除訊息（Purge）、封鎖或踢出成員。此類指令觸發時，系統立即攔截，並透過 Workstation W2 Guard 於管理私密頻道發布「審核確認卡片（顯示變更前後 Diff 與受影響範圍）」。必須由本人實體點擊核准按鈕，方可呼叫 Discord API 執行，徹底阻絕提示詞注入（Prompt Injection）風險。

## **4\. 系統技術架構**

以 `discord.py v2+` 為底座封裝標準 MCP 伺服器 `discord-admin-mcp`，直接掛載於 Hermes 主大腦。Hermes 在發起呼叫前，強制透過內建權限策略引擎（Policy Engine）解析目標操作之危害等級，嚴格受控執行。

# **六、Spoke E（新增）：自主多角色動畫茶水間生態系（Autonomous Multi-Character Chat）**

## **1\. 體驗願景**

在 `#ai-lounge` 與 `#roleplay` 等頻道中，允許多位預先設定之動畫角色（各自具備鮮明性格、獨立口癖、身世背景、好感度狀態、專屬頭像與 RVC 音色）自發展開對話。角色間能夠相互吐槽、八卦、接梗，自主推進日常小劇場。使用者可在任意時刻加入討論，角色群能即時感知並將使用者自然帶入話題。

## **2\. 四大關鍵工程架構**

```
[角色發言事件 / 定時觸發]
            │
            ▼
[發言權仲裁器 (Director Node)] ── 評估語境 ── 決定發言角色 ID、情緒、回應意圖
            │
            ▼
[防無窮迴圈護欄] ── 檢查能量值與冷卻 ── (超額則強制輸出 [END] 終止本輪)
            │
            ▼
[角色上下文組合] ── 提取專屬 System Prompt ＋ 私有記憶 ＋ 共同 LanceDB 事件
            │
            ▼
[本地 R9700 LLM 推理]
            │
            ▼
[單一後端引擎] ── 指定 Webhook username & avatar_url ──► [Discord 呈現獨立角色]
```

* **單一引擎 ＋ Discord Webhooks 角色偽裝：**  
  摒棄為每一位角色註冊獨立 Discord Bot 之低效做法（避免遭遇 Token 管理繁複、記憶體倍增與 Discord Rate Limit 封鎖）。系統採用單一後端服務，透過頻道專屬之 Webhook 動態指定 `username` 與 `avatar_url` 發送訊息，單一節點即可流暢模擬數十位外觀完全獨立之角色。  
* **發言權仲裁器（Turn-Taking Orchestrator）與防迴圈護欄：**  
  * **導演節點（Director Prompt）：** 每輪對話完畢後，由輕量化導演節點快速分析當前語境，輸出 JSON 指定「下一個發言角色 ID」及其「互動意圖（如：反駁、贊同、嘲諷、轉換話題）」，或判定目前話題已告一段落輸出 `[END]`。  
  * **能量值與冷卻預算（Energy Budget & Cooldown）：** 設定無人介入時的 AI 自主對話上限（連續 6–10 句），達到上限後自動進入待機冷卻，避免夜間 GPU 空轉消耗。定時結合 `#daily-ai-prompt` 或真實時間節點發布引導話題，開啟新一輪討論。  
* **雙層記憶架構與動態人際關係矩陣：**  
  * **共用頻道記憶（LanceDB）：** 記錄公共事件與群體歷史，所有人共享世界常識。  
  * **角色私有記憶（Graphiti 知識圖譜）：** 記錄個人對其他角色的專屬好感度、恩怨情仇與秘密標籤。例如角色 A 記住昨天被角色 B 吃掉布丁，後續對話中將主動以此作為吐槽切入點。  
* **語音茶水間同步廣播：**  
  將文字生成管道接入語音佇列，依據當前發言角色的 `voice_model_id` 即時調用對應之 CosyVoice 3 / GPT-SoVITS 產生音訊，並自動在語音頻道 `#ai-lounge` 串流播放，將文字聊天室昇華為多角色即時 AI 廣播劇。

## **3\. 角色卡片標準化契約（Character Card Schema）**

本藍圖定義統一的角色定義規範，相容 SillyTavern Character Card V2 規格並擴充多模態欄位：l  
character\_metadata:  
schema\_version: "2.0-workstation"  
character\_id: "character\_sample\_01"  
name: "艾莉亞"  
avatar\_url: "https\://minio.local/avatars/aria.png"

personality\_profile:  
summary: "傲嬌、毒舌但內心細膩的天才魔法工程師"  
speech\_style: "習慣用反問句，句尾常帶『...才不是為了你呢』"  
system\_prompt: "你是艾莉亞，生活在艾爾登工坊。面對新技術充滿好奇，但嘴上絕不服輸..."

multimodal\_bindings:  
voice\_model\_id: "aria\_v4\_gptsovits"  
rvc\_model\_path: "/mnt/c/ai\_models/\_store/protected/rvc/aria\_v2.pth"  
lora\_trigger: "aria\_anime\_style, twin\_tails"  
reference\_sheet\_path: "/mnt/c/ai\_models/\_store/refs/aria\_multiview.png"

social\_matrix:  
relationships:  
\- target\_id: "character\_sample\_02"  
affinity\_score: 45  
attitude: "經常競爭但暗中認可其程式能力"  
shared\_memories\_tag: "hackathon\_2026\_incident"

```

## 七、Spoke F（新增）：多模態互動式 RPG 冒險遊戲系統（Multimodal AI Game Master）

### 1. 體驗願景
打造超越傳統文字冒險（Text-Based Adventure）之「可玩式互動動畫電影」。系統無縫分飾客觀說書人（Game Master）與劇情內所有 NPC。伴隨冒險者的每一步抉擇，系統即時推演劇情走向，動態生成高品質場景氛圍插畫、角色立繪演出、全語音旁白對話，並於特定章節高潮時刻，將關鍵戰鬥與劇情非同步渲染為帶有音效與唇形同步之完整動畫影片。

### 2. 五大核心子系統架構
```

\[玩家輸入：按鈕點擊 / 自由文字行動\]  
│  
▼  
\[確定性遊戲狀態機 (SQLite)\] ── 執行數值扣減、背包檢視、D20 骰點檢定  
│  
▼  
\[GM 導演運算節點 (LLM)\] ── 結合狀態快照 ── 判定事件結果 ── 產出 State Diff  
│  
▼  
\[多角演出生成\] ── 分流產生旁白敘述 ＋ Webhook NPC 對白 ＋ 3-4 個互動按鈕選項  
│  
▼  
\[分層多模態管線 (Tiered Media Pipeline)\]  
├── L1 即時回合層 (3-8s)   ── FLUX 3 靜態插畫 ＋ CosyVoice 語音旁白  
├── L2 動態事件層 (15-30s) ── LTX-2.5 5s 預演 / LivePortrait NPC 說話  
└── L3 電影級過場 (離線)   ── MiniMax H3 Ref2VA 完整 24fps 劇情動畫

```

* **確定性遊戲狀態機（Deterministic State Engine）：**
  嚴格貫徹「數值與規則歸程式、情感與敘事歸 LLM」之分工鐵律。採用 Python ＋ SQLite 嚴格管理玩家生命值（HP）、魔法值（MP）、理智值（Sanity）、金幣、裝備道具、當前座標、NPC 好感度、劇情旗標（Flags）以及標準 D20 檢定機制。LLM 僅負責描述結果，絕無權限憑空改動數值或幻覺虛構道具。
* **雙軌敘事與分飾多角演出引擎（GM Director + NPC Actors）：**
  * **第一步（導演裁決）：** 接收玩家行動與狀態機骰點檢定結果，裁定動作成功或失敗，輸出數值狀態變更指令（State Diff）與本輪登場角色表。
  * **第二步（多角色演出）：** 主頻道首先以 Game Master 身分發布 Discord Embed 場景敘事卡片；隨後系統透過 Webhook 動態切換 NPC 角色之頭像與稱謂，接續發布劇情對話。
  * **第三步（動態操作面板）：** 於每回合發言結尾，自動掛載 3–4 個具備不同風險與風格之 Discord 互動按鈕（Buttons / Select Menu，例如 `[正面迎擊(力量檢定)]`, `[嘗試匿蹤(敏捷檢定)]`, `[使用道具]`），並保留「自訂行動（Modal 彈出視窗或文字訊息）」介面，支援完全自由的沙盒玩法。
* **分層多模態影音演出管線（Tiered Media Pipeline）：**
  * **L1 即時回合層（延遲 3–8 秒，每回合觸發）：** 調用 RTX 5080 執行 FLUX 3 Klein 或 Qwen-Image-2.1，結合世界觀設定與角色 LoRA 生成當前回合場景插畫；同步呼叫 CosyVoice 3 產出 GM 旁白語音檔，即時於 `#ai-story-room` 語音頻道播放。
  * **L2 動態事件層（延遲 15–30 秒，遭遇戰或關鍵對話）：** 針對特定戰鬥動態或情緒爆發點，調用 LTX-2.5 生成 5 秒快速動態預演短片；或透過 LivePortrait 即時讓 NPC 立繪開口說話。
  * **L3 電影級過場層（非同步背景任務，章節完結／頭目戰）：** 匯集該章節核心對白、角色多視角拼板、場景起始畫格與合成之音軌，經由 `gpu-lease`（BATCH 級別）排入 MiniMax H3 Ref2VA。在背景以 24fps 渲染帶有精確角色姿態、唇形對齊與 32kHz 音效之高規格動畫電影過場，渲染完成後自動標註玩家並發送至頻道。
* **世界觀連續性記憶庫（Lorebook + Visual Bible）：**
  所有登場之城鎮、武器、NPC 圖像特徵與文字設定皆自動向量化存入 LanceDB。建立專屬 Visual Bible（視覺聖經），確保冒險者在遊戲第 20 章重返起始酒館時，其建築架構、吧台光影與老闆娘服飾與第 1 章保持絕對一致。
* **存檔、時間線分歧與典藏匯出：**
  具備完整遊戲存檔控制指令：`/rpg new`（開啟新戰役）、`/rpg save`（保存進度）、`/rpg load`（載入進度）、`/rpg rewind`（回到關鍵抉擇點探索平行世界線）。冒險通關後，支援 `/rpg export` 一鍵將整場跑團的文本、插畫、音軌與影片自動編排匯出為精美的靜態 HTML 冒險故事書或 Google Docs 文件。

## 八、硬體算力排程（gpu-lease）與雙卡／三卡負載分配矩陣

### 1. 系統資源限制與拓撲基準
全工作站運行於 1250W 鈦金電源供應器與 64GB DDR5 系統記憶體之硬體邊界內。針對雙卡運作（現狀）與後續加裝第三張顯示卡（擴充期）之 VRAM 負載、優先級與排程策略進行嚴格規劃。

### 2. 硬體算力配置與任務分配矩陣

| 硬體單元與規格 | 常駐／動態服務 | gpu-lease 優先級 | 顯存（VRAM）佔用與任務職責 |
| :--- | :--- | :--- | :--- |
| **AMD Radeon R9700 (32GB)**<br>常駐推理中樞 | 統一推理端點 `:8080`<br>(Qwen3.8 / Cydonia 創作微調版) | 常駐獨占（不參與搶佔排程） | 佔用約 26-28GB。<br>承載 Hermes 主大腦決策、Server Admin 政策審查、多角色茶水間導演與 NPC 思考、RPG 狀態推演、虛擬夥伴大腦、歌詞生成 |
| **NVIDIA RTX 5080 (16GB)**<br>現役高速視覺主力 | 即時互動與影音生成管線 | **HIGH（最高優先）：**<br>Elio 語音夥伴即時 TTS+Live2D、RPG L1 單回合配圖與旁白<br><br>**INTERACTIVE（互動佇列）：**<br>SAM 2 遮罩追蹤、RVC 變聲、LTX-2.5 動態預演、ACE-Step 旋律生成<br><br>**BATCH（離線排程）：**<br>H3 Ref2VA 電影級長片、Wan 2.2 角色置換、模型 SFT 批次訓練 | 彈性調度（0-16GB）。<br>當 HIGH 優先級任務（如 Elio 通話或 RPG 玩家回合）觸發時，排程器立即暫停（Pause）或移出 BATCH 級別之擴散影片渲染，保障互動延遲小於 2 秒 |
| **NVIDIA RTX 3090 (24GB)**<br>未來擴充第三卡（PCIe 4.0 x4） | 語音音訊中樞 ＋ 3D 生成 ＋ 向量庫背景維運 | **常駐轉移 ＋ 獨立佇列：**<br>徹底接管所有音訊與全雙工管線 | 佔用 18-22GB。<br>常駐全雙工 SenseVoice + CosyVoice 3 + RVC 音訊伺服器；常駐 LanceDB 向量提取與 CAM++ 聲紋庫；負責 TRELLIS 64³ 3D 資產生成。**效益：徹底解放 RTX 5080，實現視訊夥伴聊天與 4K 影片生成零衝突並行** |

## 九、分階段實作路線圖與新子專案開立標準規範

### 1. 專案執行排程（嚴格對齊 2026-12-13 ADR-001）
* **階段一：完成 3D 基礎底座（進行中）**
  * 專注收尾 Spoke B（3D Factory 跨引擎資產與遊戲開發）。
  * 產出標準化 3D 角色模型、SMPL-X 骨骼重定向資產與 Blender 4.5 三渲二渲染管線，作為後續 Spoke A、C、F 之資產基石。
* **階段二：特權總控與 Discord 管理中樞落地（緊接啟動）**
  * 完成「本地 Coding Agent／本地模型／Hermes／OpenClaw／Discord Bot 實戰調校」專項。
  * 開立並部署 Hub 特權模組 **Discord Server Admin Agent**，打通 W2 Guard 三級核准機制與災難備份管線，建立 Discord 生態基礎設施。
* **階段三：聲音工程與動畫二創升級（創作底座）**
  * 開立 **Spoke D（Audio & Music Lab）**，實作大雜燴音檔自動洗音、聲紋撈取、少樣本訓練與零樂理翻唱 API。
  * 將 Spoke D 之聲音能力橫向注入 **Spoke A（H3 Studio）**，完成動畫角色替換與 Head Swap 完整產線，並升級 **Spoke C（Elio Persona）** 視訊夥伴語音端點。
* **階段四：多角色互動與多模態遊戲生態（高階多模態整合）**
  * 基於統一角色卡片標準（Character Card Schema）開立 **Spoke E（自主多角色動畫茶水間）**，上線 Webhook 角色偽裝與導演仲裁器。
  * 開立 **Spoke F（多模態互動式 RPG 冒險引擎）**，整合狀態機、多模態影音管線與分歧世界線。
  * 安裝第三卡 RTX 3090，解鎖全系統無延遲全並發運作。

### 2. 新子專案標準開立檢查表（New Spoke Checklist）
未來每開立一個全新子專案 Notebook 或工程目錄時，必須嚴格依序完成以下檢核：

* [ ] **獨立目錄與版本控制：** 於工作站建立專屬目錄，初始化獨立 Git Repo，並配置遠端 GitHub 專屬儲存庫。
* [ ] **雙向同步鏈路配置：** 執行 `init-gdrive-sync`，建立本地端與 Google Drive 之鏡像備份與雙向同步，防止本機硬體毀損。
* [ ] **專屬 Gemini Notebook：** 建立專屬 Notebook，於系統 Context 明確載入主控架構規格與當前最新狀態。
* [ ] **LLM 推理端點統一：** 程式碼內嚴禁私自加載重複的大型語言模型，一律透過 HTTP/WebSocket 呼叫主控端點 `:8080`（或 `:8082` / `:8083`）。
* [ ] **資源排程納管（gpu-lease）：** 凡涉及 GPU 顯存之計算（生圖、生影片、TTS、訓練），必須實作向中央 `gpu-lease` 申請 Lease 之機制，嚴格遵守 HIGH / INTERACTIVE / BATCH 三級優先權與退讓規範。
* [ ] **模型權重引用規範：** 模型檔一律存於 `/mnt/c/ai_models/_store` 並以唯讀軟連結（Symlink）掛載至專案目錄內，絕對禁止將公用權重重複下載至個人子目錄，受保護資產（個人 LoRA/RVC）嚴禁覆寫。
* [ ] **安全操作對接：** 凡包含檔案刪除、特權變更或高負載呼叫之指令，必須介接 Workstation W2 Guard 審核按鈕卡片，完成合規安全審查。
```

