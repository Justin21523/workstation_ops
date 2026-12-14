# **2026 年底 RTX 5080 16GB（Blackwell sm\_120）2D 動漫風格融合、原創角色 LoRA 訓練與自動化影音資料集管線深度工程報告**

截至 2026 年 12 月，要在配備 NVIDIA RTX 5080 16GB（Blackwell sm\_120、PyTorch 2.7/2.8、CUDA 12.8/13，並嚴格透過 gpu-lease 排程）與常駐 Qwen3.8-27B（:8080/:8082）之 AMD Radeon AI PRO R9700 32GB、Ryzen 9 9950X 及 64GB DDR5 RAM 的雙卡工作站上建構完整動漫 IP 生產管線，最穩健的工程架構是採取 **SDXL 動漫生態系與新一代 DiT 模型雙軌分工**  
1  
。在多風格融合、跨姿態原創角色（OC）LoRA 訓練與多 LoRA 權重疊加方面，Illustrious XL v2.0 STABLE（以及個人非商研究用途的 NoobAI-XL v-prediction）憑藉中立畫風解耦與低記憶體開銷仍是主力；而在多視角幾何修補、多參考圖編輯與原生透明圖層產出上，工作站已安裝的 flux3-image-klein（FLUX 3 Image Klein）與 qwen\_image（Qwen-Image 2.1）則可在 FP8 量化與 CPU Block Swap 策略下發揮 DiT 架構的空間一致性優勢  
3  
。  
在資料集前處理與訓練自動化層面，工作站可透過純命令列（Headless CLI）管線將原始動漫影集拆解為多模態資產：利用 PySceneDetect 切割鏡頭、以 pHash/DINOv2 搭配運動模糊與硬字幕過濾清除冗餘影格、透過 Grounding-DINO、SAM 3 與動漫專精去背模型 BiRefNet-ToonOut 抽離前景並進行長寬比分桶，再分流至 Track A（WD14 Danbooru 標籤策略）與 Track B（完全卸載至 R9700 Qwen3.8-27B 生成自然語言描述）  
1  
。針對 sm\_120 訓練，核心相容性關鍵在於捨棄於部分 PyTorch 2.8 Blackwell 環境存在衝突的 xformers 並全面啟用 PyTorch 原生 SDPA，同時搭配自動化 DINOv2 與 R9700 VLM 盲測篩選最佳 Epoch，再將產出的 2048×2048 嚴格對齊正交四視圖匯入 Spoke B（TRELLIS.2 / Pixal3D-MV 搭配 SkinTokens 自動綁骨產出 .glb/.vrm）與 Spoke A（MiniMax H3 Ref2VA / Wan 2.2）  
2  
。  
導入前必須明確掌握三項實務邊界與證據限制。第一，**授權紅線區隔產線**：依據模型卡與官方條款，NoobAI-XL 與 Qwen-Image 2.1（Qwen Research License）皆嚴格限制僅供非商業研究評估，不可直接用於商業 IP 交付；Pony V7 與 FLUX 3 Image Klein 分別設有年營收 100 萬美元與 500 萬美元及應用場景限制，商業產線應優先建立於 Illustrious XL v2.0（OpenRAIL-M）、FLUX.2 \[klein\] 4B 或 Z-Image（Apache 2.0）之上  
4  
。第二，**嚴格唯讀隔離**：位於 /mnt/c/ai\_models/ 的既有權重已受 chattr \+i 保護，任何新訓練 LoRA 皆須輸出至隔離目錄並以唯讀軟連結（Read-only Symlink）掛載  
1  
。第三，**公開基準測試缺口**：目前外部公開來源尚無統一針對 RTX 5080 sm\_120 橫向實測 kohya\_ss、ai-toolkit、musubi-tuner、OneTrainer 與 LoRA-Dataset-Coach 的訓練吞吐量基準表，亦缺乏 FLUX 3 Image Klein 微調、JoyCaption、Pixal3D-MV 及 MiniMax H3 Ref2VA 的獨立 16GB 實測數據；下文數據將明確區分公開實測紀錄（含 16GB Blackwell RTX 5070 Ti 社群測試）與為 RTX 5080 16GB 校準之目標預算  
17  
。

## **2026 年底動漫基底模型與 LoRA 生態系統深度比較**

2026 年底的動漫擴散模型已分化為兩大陣營：沿用 SDXL UNet 架構並以 Danbooru 標籤精準解耦畫風與角色的成熟生態，以及依賴大型視覺語言編碼器、以自然語言與多參考圖驅動空間結構的 Diffusion Transformer（DiT）新世代架構  
2  
。兩者並非單純替代關係，而是在風格自由度、LoRA 堆疊耐受度與 16GB 顯示記憶體效率之間各自承擔不同任務  
2  
。

### **多風格融合與原創 IP 美學塑造**

在融合多種喜愛畫風以建立全新原創 IP 的任務中，Illustrious XL v2.0 STABLE 具備目前最平衡的基底特性  
3  
。依據技術評析與 OnomaAI 模型資料，Illustrious XL 延續自 Kohaku XL Beta 5 並使用截至 2024 年 8 月的 Danbooru 資料集訓練，v2.0 STABLE 擷取自 cosine annealing 學習率排程的最終收斂階段，在官方版本中擁有最高的 TrueSkill 評分，並能以約 50/50 的比例同時解析 Danbooru 標籤與自然語言描述  
4  
。正因官方 v2.0 STABLE 本身刻意保留樸素中立的畫風，工程師可以透過不同權重的 Style LoRA（例如賽璐珞線稿配搭水彩厚塗）進行精細調和而不易受到底座既有美學干擾；相較之下，社群融合版（如 Smooth Mix Illustrious）雖能以極短提示詞直出完稿，卻會限制多畫風混合的可塑性  
3  
。至於 OnomaAI 後續推出的 Illustrious-Lumina（基於 Lumina-Image-2.0 的 2B DiT，Apache 2.0）與 Illustrious Z，以及僅託管於官方平台的 v3.x 版本，在本地深度 LoRA 工具鏈成熟度上仍以 v2.0 STABLE 為核心基礎  
4  
。  
NoobAI-XL（由 Laxhar Dream Lab 基於 Illustrious v0.1 進一步擴充至完整 Danbooru2024 與 e621 資料集，合計約 1,300 萬張影像、為基礎 Illustrious 的五倍資料量）衍生出 ChromaYume NoobAI-XL、Cat Carrier 與 Cat Tower 等社群改版，並提供 epsilon 與 v-prediction（v-pred）兩種預測模式  
4  
。社群評析指出，v-pred 分支在動態對比、極端暗亮部光影與漸層色彩融合上明顯超越傳統 epsilon 分支，非常適合融合帶光影層次的厚塗與卡通插畫；但 v-pred **不支援 Karras 排程器**，推論時必須固定選用 Euler 或 DDIM（建議 25–40 steps、CFG 5–7），否則畫面會失去對比而顯得灰白破碎  
4  
。  
Pony Diffusion XL 的兩代架構在風格融合上呈現明顯斷層  
18  
。SDXL 架構的 Pony V6 XL（訓練於約 260 萬張 50/50 SFW/NSFW 涵蓋動漫、卡通與獸人的資料集）在 2.5D 與美式卡通混合表現亮眼，然而模型本身具備極強的內建畫風偏好，且高度綁定 score\_9, score\_8\_up, score\_7\_up 等評分標籤，外掛額外 Style LoRA 時較容易發生畫風磁吸或色彩過曝，常需壓低 LoRA 權重或進行 Block Weighted Merging 平衡  
3  
。2026 年接班的 Pony V7 則徹底捨棄 SDXL，轉向 7B 參數的 AuraFlow 架構（T5 文字編碼器與舊版 4-channel SDXL VAE），雖然藉由自然語言混合提示詞改善了風格聚類與暗亮景生成，但 PurpleSmartAI 官方模型卡亦直言：由於舊版 VAE 限制與訓練尚待加強，V7 在部分畫風下仍可能出現人臉與小細節劣化（須待 V7.1 修正）  
13  
。  
在 **DiT 模型陣營**中，多風格融合不再受限於 Danbooru 詞彙邊界  
2  
。Black Forest Labs 於 2026 年 10 月發布開源權重的 FLUX 3 Image Klein（5.6B 參數，提供 Base 與 Distilled 版，承接自 4B/9B 的 FLUX.2 \[klein\]）擅長透過自然語言結合最多 10 張參考圖渲染氛圍光影，不過社群評測亦觀察到其在圖像編輯模式下偶有全圖偏紅的色偏問題  
6  
。Alibaba Qwen 團隊於 2026 年 9 月發布的 Qwen-Image 2.1（7B Single-Stream DiT 搭配 Qwen3-VL-8B-Instruct 與 64-channel RGBA VAE，後續追加 8-step Turbo 版）則統一了生成與編輯管線，同樣支援最多 10 張參考圖與中英文字體排版，並能直接輸出帶連續 Alpha 透明通道的圖層素材  
6  
。Tongyi-MAI 的 Z-Image（6B S3-DiT \+ Qwen3-4B）及其 8-step 蒸餾版 Z-Image-Turbo 具備優秀的雙語文字渲染與人像光影質感，但社群使用者回饋顯示，若欲將其用於純正 2D 動漫風格融合，仍須先掛載自訓的動漫 Style LoRA 加以引導  
16  
。

### **原創角色跨姿態與表情一致性**

要在劇烈俯仰角度、動態打鬥姿態或誇張顏藝下維持原創角色的髮飾、瞳孔構造與服裝層次不漂移，SDXL 家族與 DiT 家族遵循完全不同的技術機制  
2  
。在 SDXL 路線中，Illustrious XL v2.0 與 NoobAI-XL 對精細 Danbooru 特徵詞彙的綁定非常敏感，只要在訓練角色 LoRA 時建立乾淨的特徵標籤隔離，便能穩定在換裝與表情切換時保持一致特徵  
2  
；Pony V6 XL 對誇張肢體動態的表現力雖強，卻最容易將訓練集中的常見姿勢一起寫死進觸發詞（overfitting to pose），對訓練資料角度多樣性要求最高  
2  
。  
相較之下，FLUX 3 Image Klein 與 Qwen-Image 2.1 仰賴視覺語言編碼器與高維度空間注意力，在**無額外微調或搭配一致性 LoRA 的多參考圖工作流**下即可維持極高的角色外觀保真度  
6  
。實測評論指出，Qwen-Image 2.1 在單純編輯時雖偶有像素輕微偏移或局部細節改動，但搭配一致性 LoRA 後穩定度大幅提升，官方亦展示可直接由角色三視圖延伸生成連續分鏡畫面；FLUX 3 Image Klein 則透過多參考圖輸入把關物件與服飾一致性，在跨場景構圖上極具優勢  
6  
。

### **多視角三視圖與表情設定板生成能力**

針對 Front / Back / Left / Right A-Pose 四視圖與表情設定板生成，Illustrious XL v2.0 與 NoobAI-XL 原生即具備優異的 character sheet, multiple views, front view, back view, side view, A-pose, orthographic 構圖語意，搭配 OpenPose 或 Lineart ControlNet 能穩定產出線稿清晰、無雜亂光影干擾的平面設計稿  
2  
。Pony V6 XL 則經常在繪製背面視角時出現角色頭部強制轉回正面（回頭偏差）的現象，必須透過嚴格負面提示詞排除並配合骨架引導才能對齊  
7  
。  
在 DiT 陣營中，FLUX 3 Image Klein 導入了 **0–1000 畫布座標 Bounding Box 版面控制**，允許工程師直接界定四個視角在 2K 畫布中的水平排列區間與相對尺度（須注意官方模型卡特別澄清 BBox 僅作位置與尺度引導，並非保證框外像素絕對不變的硬遮罩）  
6  
。Qwen-Image 2.1 除了可吃入多張局部特寫參考圖拼組設定板外，其原生 **RGBA 透明背景輸出**能力可直接生成去背的單一視角元件，不過部分後端（例如未合併前的 vLLM-Omni 預覽配方將參考圖上限鎖在 4 張）在實際支援數量上仍與 Diffusers／ComfyUI 範本有所差異，正式導入前須依實際執行後端逐項驗證  
6  
。

### **LoRA 疊加相容性、授權邊界與 16GB VRAM 效率比較**

在本地 16GB 環境下建置可長期維護的 LoRA 資產庫，必須嚴格區隔不相容的權重生態系：Illustrious 與 NoobAI epsilon 的 LoRA 生態高度互通，但 NoobAI v-pred 必須使用開啟 v\_parameterization 訓練的專用 LoRA；更重要的是，Illustrious**/**NoobAI **與** Pony V6 **的 LoRA 互不相容**，而 Pony V7**（AuraFlow）亦完全不相容** Pony V6**（SDXL）既有龐大的 LoRA 庫**  
4  
。以下彙整 2026 年底各主流動漫基底模型在 RTX 5080 16GB 環境的關鍵規格、VRAM 實測與目標預算，以及授權邊界：

| 模型生態與版本 | 架構與提示詞語法 | 多風格融合度 | 原創角色一致性 | 多視角三視圖能力 | LoRA 疊加與生態相容性 | 16GB VRAM 效率（公開實測與工作站預算） | 授權邊界與商業合規條件 |
| :---- | :---- | :---- | :---- | :---- | :---- | :---- | :---- |
| Illustrious XL v2.0 STABLE | SDXL UNet；Danbooru Tags \+ 50% 自然語言 4 | 極佳（中立畫風，適合多風格疊加解耦） 3 | 優良（標籤綁定準確，抗服裝滲色） 2 | 佳（配合 ControlNet 對齊穩定） 3 | 極佳（可穩定疊加多組 LoRA；互通 NoobAI eps，不互通 Pony） 2 | 壓縮 FP16 檔約 6.5 GB，社群建議 8 GB+ VRAM 18 ；工作站推論預算 6.5–9.2 GB、訓練預算 9.5–12.0 GB 2 | CreativeML OpenRAIL-M（v2.0）；早期 0.1/1.x 須另行核對 OnomaAI 條款 4 |
| NoobAI-XL (eps / v-pred) | SDXL UNet；Danbooru2024 \+ e621 標籤 4 | 優良（v-pred 色彩與光影融合更佳） 3 | 佳（約 1,300 萬張訓練資料深度知識） 12 | 佳（v-pred 須配 Euler/DDIM，禁用 Karras） 12 | 佳（eps 通用 Illustrious LoRA；v-pred 須配專用 v-pred LoRA） 4 | 模型本體 6.46 GB（pruned fp16），建議 8 GB+ VRAM 12 ；工作站訓練預算 11.0–13.0 GB 3 | **禁止商業使用**（依據模型卡與技術指南，含販售生成圖片，僅限個人非商） 12 |
| Pony Diffusion XL V6 | SDXL UNet；score\_\* / source\_\* / rating\_\* 前綴 18 | 中等（強風格磁吸效應，易蓋過外掛畫風） 3 | 極佳（肢體張力強，但易對姿勢過擬合） 2 | 中上（背面視角易轉頭，須強化負面約束） 7 | 專屬龐大 LoRA 庫，與 Illustrious/非 Pony 模型混用易溢色 3 | 檔約 6.9 GB \+ 335 MB VAE，建議 7.7–8 GB VRAM 18 ；工作站訓練預算 \~11.8 GB 2 | 具非商業與託管限制，商業發布須另外取得授權 23 |
| Pony V7 Base | AuraFlow 7B DiT \+ T5 \+ 4-ch SDXL VAE；混合自然語言 13 | 優良（支援自然語言風格描述與聚類） 13 | 佳（多角色空間理解提升，細節待 V7.1 修補） 13 | 佳（768–1536px 構圖佳，但舊版 VAE 易損臉部細節） 13 | 生態尚早期（完全不相容 V6 LoRA） 18 | 原始體積龐大（未量化約 22+ GB），須靠 GGUF 4/8-bit 壓進 16GB 推論 22 | Pony License（個人及年營收 \<100 萬美元公司可商用；禁止推理 API 服務與專業影視製作） 13 |
| FLUX.2 \[klein\] (4B/9B) 與 FLUX 3 Image Klein (5.6B) | DiT；FLUX 3 Klein 為 5.6B \+ 最多 10 參考圖 \+ BBox 控制 6 | 優良（自然語言精準融合，FLUX 3 編輯偶見偏紅） 2 | 極佳（多參考圖空間比例維持穩定） 6 | 極佳（BBox 0–1000 版面引導與 2K 輸出） 6 | FLUX.2 有完整 musubi-tuner / ai-toolkit 支援；FLUX 3 訓練生態待核對 31 | 8GB 筆電跑 FLUX 3 GGUF Q4 含卸載佔 4.5–5.6 GB 33 ；工作站 FP8 推論預算 7.5–11.0 GB、FLUX.2 訓練預算 14.0–15.5 GB 3 | FLUX.2 Klein 4B 為 **Apache 2.0**；9B 非商用；FLUX 3 Klein 為 FLUX Kommunity License v1.0（合計年營收 \<500 萬美元可商用，須附 AI 揭露與審核） 6 |
| Qwen-Image 2.1 (Base / Turbo) | 7B Single-Stream DiT \+ Qwen3-VL-8B \+ 64-ch RGBA VAE（約 33.1 GB） 15 | 優良（生成編輯一體，文字渲染強，偶見偏黃或顆粒感） 17 | 極佳（支援最多 10 參考圖與一致性 LoRA） 6 | 極佳（支援原生 RGBA 透明輸出與三視圖轉分鏡） 15 | musubi-tuner-scripts 提供專屬預設，不可沿用舊版快取 34 | 社群實測 RTX 5070 Ti 16GB 跑 1024²/20 steps 峰值 \~13.9 GB（約 25s，須卸載編碼器） 17 ；訓練須 FP8/Block Swap 35 | **Qwen Research License**（僅限研究評估，商業用途須另取授權） 15 |
| Z-Image / Z-Image-Turbo | 6B S3-DiT \+ Qwen3 text encoder；雙語排版（Turbo 8-step） 16 | 中上（原生寫實偏重，純 2D 動漫須搭配 Style LoRA） 24 | 佳（未蒸餾 Base 版支援 CFG 3–5 與負面提示詞） 16 | 佳（Turbo 8-step 適合極速草圖，最高 1536²） 36 | Turbo 微調須掛載 zimage\_turbo\_training\_adapterV2 去蒸餾 38 | 4090 測 BF16 1024² 約 22.3 GB（Weights 12 GB \+ TE 8 GB），16GB 須依賴 FP8/CPU 卸載 16 ；訓練目標 12–15.5 GB 38 | **Apache 2.0**（完全開放商用） 16 |

## **自動化原始動漫影音轉多模態資料集管線**

將原始動漫影集（.mkv 或 .mp4）轉化為可直接餵給 SDXL 與 DiT 雙路線訓練的高品質資料集，最大工程障礙在於電視動畫普遍採「一拍三」的有限動畫節奏，影格之間充滿重複靜止畫面、高速動態塗抹幀（smear frames）、硬體內嵌字幕與電視台水印  
2  
。透過全自動無介面 CLI 管線將視覺計算交給 RTX 5080（經由 gpu-lease 排程），並將自然語言描述完全卸載至 AMD Radeon AI PRO R9700 32GB，能徹底避免雙工作負載彼此搶佔 16GB 顯示記憶體  
2  
。

| 處理階段 | 核心技術元件 | 輸出資產格式 | 工程過濾邏輯與門檻設定（含經驗值標註） | 運算資源與排程分配 |
| :---- | :---- | :---- | :---- | :---- |
| 1\. 鏡頭邊界切割 | PySceneDetect (scenedetect) | 原始影音 → 鏡頭代表關鍵影格 2 | 採 detect-content（建議經驗門檻 \-t 27.0）切分鏡頭切換點，並擷取每鏡頭固定幀數避免過度抽取靜止片段 3 | Ryzen 9 9950X 多核心解碼 |
| 2\. 品質與感知去重 | OpenCV \+ pHash \+ DINOv2 (dinov2\_vits14) | 關鍵影格 → 去重複且無模糊無字幕影格 2 | 經驗門檻：Laplacian 方差 \<100.0 剔除動態模糊幀；底部 15% 區域透過 Canny 邊緣密度檢出硬字幕後裁除；以 pHash 漢明距離 \<4 初篩搭配 DINOv2 餘弦相似度 \>0.88–0.92 移除近似連拍（實務須依動畫幀率抽樣校準） 2 | CPU（OpenCV / pHash）+ RTX 5080（DINOv2，gpu-lease BATCH） |
| 3\. 主體偵測與動漫去背 | Grounding-DINO \+ SAM 3 \+ BiRefNet-ToonOut | 潔淨影格 → 前景角色裁切圖與 RGBA Alpha 圖層 2 | Meta SAM 3 支援開放式語彙文字與範例追蹤，官方文件稱在影片追蹤可於 30 ms 處理超過 100 個目標並支援跨影格鎖定（亦可結合 Grounding-DINO BBox 引導） 2 ；去背選用 joelseytre/toonout（MIT），依 Muratori & Seytre 論文（arXiv:2509.06839）於 1,228 張 CC-BY 4.0 動漫測試集實測，在 1024² 下將像素準確率由原生 BiRefNet 的 95.3% 提升至 99.5%（BIoU 誤差由 11.5% 降至 4.0%） 8 | RTX 5080（gpu-lease BATCH 佇列） |
| 4\. 長寬比分桶對齊 | Python Bucketing 分類器 | 前景圖 → 分桶訓練影像 2 | 依據原始比例歸入目標桶（如 1024×1024、896×1152、1152×896、832×1216），SDXL 對齊 64px、Qwen/DiT 對齊 32px（8× VAE × 2×2 patch）；超大圖向下縮放、過小圖絕不強行放大 2 | Ryzen 9 9950X \+ NVMe 讀寫 |
| 5\. 雙軌自動標註 | Track A：WD14 Tagger；Track B：R9700 Qwen3.8-27B（或 JoyCaption） | 影像 → .txt（標籤）與 .caption（自然語言） 2 | Track A 依生態套用前綴隔離與特徵 Tag Dropout；Track B 經由區域端點 http\://127.0.0.1:8080 由 R9700 批次生成詳細長句描述 2 | Track B **0 GB** 佔用 RTX 5080，全數由 R9700 32GB 承擔 3 |

### **雙軌自動化標註策略**

雙軌標註的核心原則是「訓練標籤語言必須嚴格匹配目標基底模型的原生分佈」  
30  
。針對 **Track A（Danbooru 標籤策略，服務** Illustrious**、**NoobAI **與** Pony V6**）**，當透過 WD14 提取原始標籤後，必須執行嚴格的清洗與位置規範：首先將原創角色專屬觸發詞與類別 Token（例如 oc\_aria\_anime, 1girl）固定置於最前端；其次依據「寫入標籤的特徵在推論時保持可編輯，被刻意省略的特徵則會被吸收進觸發詞」之原則，針對原創角色與生俱來的固定特徵（如特定瞳色、髮型、專屬頭飾）實施 10%–15% 的隨機 Tag Dropout 或選擇性剔除，迫使模型將外觀特徵穩固綁定至觸發詞，而保留表情、姿勢與背景標籤的調控彈性（風格訓練時則反過來對畫風標籤執行 5%–10% Dropout 避免畫風僵化）  
1  
。更關鍵的是品質前綴隔離：唯有目標為 Pony V6 時才應在句首加上準確的 score\_9, score\_8\_up, score\_7\_up, source\_anime, rating\_safe（錯誤的 source\_\* 會直接對梯度導入雜訊）；絕不可將 score\_\* 標籤複製給 Illustrious 或 NoobAI 資料集，後者應維持純淨 Danbooru 標籤或適度加入 masterpiece, best quality  
2  
。  
針對 **Track B（VLM 自然語言描述，服務** FLUX.2/3 Klein**、**Qwen-Image 2.1 **與** Z-Image**）**，由於工作站文件提到的 JoyCaption 在現有研究資料中並無獨立技術評測數據，在本地實務上應直接以常駐於 AMD R9700 32GB（:8080/:8082）的本地 Qwen3.8-27B **Vision API** 為主力  
2  
。透過系統提示詞要求 VLM 將觸發詞置於句首，並嚴格分層描述「角色外貌與服裝材質」、「動作與視角構圖」、「線條粗細與賽璐珞／厚塗上色光影」，同時禁止輸出空泛的品質形容詞，即可產出最適合 DiT 文字編碼器注意力的結構化長句  
2  
。

### **無介面 CLI 擷取與雙軌打標實作範本**

以下腳本示範將原始動漫影片轉化為雙軌資料集的無介面執行流程（註：專案客製化封裝路徑如 extract\_sam3\_toonout.py 與 wd14\_policy\_tagger.py 需替換為本機實際環境路徑）：

```sh
#!/usr/bin/env bash
set -euo pipefail

INPUT_VIDEO="$1"
WORK_DIR="$2"
CHAR_QUERY="$3"                  # e.g., "anime girl with blue twintails"
TRIGGER_WORD="$4"                # e.g., "oc_aria_anime"
TARGET_ECOSYSTEM="${5:-illustrious}" # "illustrious" or "pony"

RAW_DIR="${WORK_DIR}/00_scene_frames"
CLEAN_DIR="${WORK_DIR}/01_dedup_clean"
RGBA_DIR="${WORK_DIR}/02_toonout_rgba"
DATASET_DIR="${WORK_DIR}/03_final_dataset"

mkdir -p "$RAW_DIR" "$CLEAN_DIR" "$RGBA_DIR" "$DATASET_DIR"

# 1. PySceneDetect shot boundary cutting
scenedetect -i "$INPUT_VIDEO" \
  detect-content -t 27.0 \
  save-images --output "$RAW_DIR" --num-images 3

# 2. Motion-blur filter, lower-15% hard-subtitle crop, pHash + DINOv2 deduplication
gpu-lease run --priority BATCH --vram 4G -- python3 - << 'EOF' "$RAW_DIR" "$CLEAN_DIR"
import os, sys, glob, cv2, torch, imagehash
import numpy as np
from PIL import Image

raw_dir, clean_dir = sys.argv[1], sys.argv[2]
device = "cuda" if torch.cuda.is_available() else "cpu"
dinov2 = torch.hub.load("facebookresearch/dinov2", "dinov2_vits14").to(device).eval()

def embed_image(pil_img):
    arr = torch.from_numpy(np.array(pil_img.resize((224, 224)))).permute(2, 0, 1).float() / 255.0
    with torch.no_grad():
        feat = dinov2(arr.unsqueeze(0).to(device))
    return torch.nn.functional.normalize(feat, dim=-1)

kept_phashes, kept_feats = [], []
for idx, p in enumerate(sorted(glob.glob(os.path.join(raw_dir, "*.*")))):
    bgr = cv2.imread(p)
    if bgr is None:
        continue
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    # Heuristic motion-blur threshold
    if cv2.Laplacian(gray, cv2.CV_64F).var() < 100.0:
        continue
    # Check lower 15% subtitle zone via Canny edges; crop if hard-sub detected
    h, _ = gray.shape
    sub_edges = cv2.Canny(gray[int(h * 0.85):, :], 100, 200)
    if (sub_edges > 0).mean() > 0.05:
        bgr = bgr[:int(h * 0.85), :]
    pil_rgb = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    ph = imagehash.phash(pil_rgb)
    if any((ph - prev_ph) < 4 for prev_ph in kept_phashes):
        continue
    feat = embed_image(pil_rgb)
    if any(torch.mm(feat, prev.t()).item() > 0.90 for prev in kept_feats):
        continue
    kept_phashes.append(ph)
    kept_feats.append(feat)
    pil_rgb.save(os.path.join(clean_dir, f"clean_{idx:05d}.png"))
EOF

# 3. SAM 3 open-vocabulary tracking/bbox + BiRefNet-ToonOut (MIT) cutout + Bucketing
# [Placeholder wrapper path: replace with local Grounding-DINO/SAM3 + ToonOut script]
gpu-lease run --priority BATCH --vram 10G -- \
  python3 ./scripts/extract_sam3_toonout.py \
    --input_dir "$CLEAN_DIR" \
    --output_dir "$RGBA_DIR" \
    --text_prompt "$CHAR_QUERY" \
    --toonout_repo "joelseytre/toonout" \
    --bucket_align 64

# 4. Dual-Track Captioning
# Track A: WD14 Danbooru tags (.txt)
# [Placeholder wrapper path: replace with local WD14 tagger policy script]
python3 ./scripts/wd14_policy_tagger.py \
  --image_dir "$RGBA_DIR" \
  --output_dir "$DATASET_DIR" \
  --trigger_word "$TRIGGER_WORD" \
  --target_ecosystem "$TARGET_ECOSYSTEM" \
  --char_dropout_rate 0.15 \
  --style_dropout_rate 0.10

# Track B: Natural-language captions (.caption) offloaded to AMD R9700 Qwen3.8-27B (:8080)
python3 - << 'EOF' "$DATASET_DIR" "$TRIGGER_WORD"
import os, sys, glob, base64, requests

ds_dir, trigger = sys.argv[1], sys.argv[2]
VLM_URL = "http://127.0.0.1:8080/v1/chat/completions"

for img_p in sorted(glob.glob(os.path.join(ds_dir, "*.png"))):
    cap_path = os.path.splitext(img_p)[0] + ".caption"
    with open(img_p, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    payload = {
        "model": "qwen3.8-27b-vision",
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                {"type": "text", "text": (
                    f"Start directly with '{trigger}'. Describe this 2D anime character in natural language: "
                    "hairstyle, eye design, outfit layers, pose, expression, camera framing, lineweight, and shading style. "
                    "Do not include generic quality tags."
                )}
            ]
        }],
        "temperature": 0.2,
        "max_tokens": 250
    }
    resp = requests.post(VLM_URL, json=payload, timeout=45)
    resp.raise_for_status()
    with open(cap_path, "w", encoding="utf-8") as out:
        out.write(resp.json()["choices"][0]["message"]["content"].strip())
EOF
```

## **16GB Blackwell sm\_120 LoRA 訓練工具鏈稽核與超參數實戰指南**

### **Blackwell sm\_120 相容性與訓練工具鏈稽核**

NVIDIA RTX 5080 屬於 Compute Capability 12.0（sm\_120）Blackwell 架構，必須在符合驅動版本的 **CUDA 12.8 以上（**cu128 **或** cu130**）搭配 PyTorch 2.7/2.8** 運作，否則將會觸發 no kernel image is available 執行錯誤  
10  
。針對這套環境，公開技術文件與 GitHub Issue 追蹤揭露了兩項最常導致訓練中斷的基礎設施陷阱：第一，**注意力後端相容性**—社群於 ComfyUI 與 Kohya\_ss 的 RTX 50 系列實測回報指出，在 Windows Blackwell 環境下 torch 2.8.0 曾缺乏可正常運作的 xformers wheel（即使 torch 2.7.1 配 xformers 0.0.31.post1 亦出現相容問題，僅 torch 2.7.0 搭配 xformers 0.0.30 有用戶回報可行），而 flash-attn 2.8.3.post2 的官方預編譯 Linux wheel 亦僅涵蓋 PyTorch 2.4–2.8 與 CUDA 12，升級至 CUDA 13 後須手動使用 nvcc 與 ninja 從原始碼編譯；因此在所有訓練腳本上全面採用 PyTorch 原生 SDPA**（**\--sdpa**）** 是最穩健且免編譯的選擇  
3  
。第二，**量化時期的系統虛擬記憶體壓力**—GitHub Issue（ostris/ai-toolkit\#799）顯示，在 Windows 環境以 ai-toolkit 對 Qwen3 系列文字編碼器進行 QFloat8 量化時，若系統分頁檔（Page File）容量不足會立刻發生 c10.dll 記憶體區段錯誤（0xc0000005），因此在 64GB DDR5 RAM 的工作站上仍須確認系統虛擬記憶體上限充足  
47  
。  
針對五大訓練與輔助工具鏈，目前缺乏跨全工具鏈在同一 RTX 5080 16GB 上的公開速度對照實驗，但依據各官方儲存庫文件、開發者配置指南與 GitHub 追蹤紀錄，其架構支援範圍與 16GB sm\_120 適配能力整理如下：

| 工具鏈名稱 | 涵蓋基底架構 | Blackwell sm\_120 與 16GB VRAM 適配狀態 | 關鍵工程優勢與已知限制 |
| :---- | :---- | :---- | :---- |
| kohya\_ss / sd-scripts | SD1.5、SDXL、Illustrious、NoobAI、Pony V6、FLUX.1、Lumina、Anima 32 | 成熟穩定（bf16 \+ \--fp8\_base \+ \--sdpa \+ \--cache\_latents\_to\_disk） 1 | SDXL 標籤生態主力；完整支援 NoobAI \--v\_parameterization 與 \--zero\_terminal\_snr，並移植 Musubi H2D-only Block Swap；**官方已不再納入** FLUX.2/3**、**Qwen-Image **與** Z-Image 32 |
| ai-toolkit (Ostris, MIT) | FLUX.1/2、Z-Image / Turbo、Qwen-Image / Edit、SDXL 32 | 支援低 VRAM（low\_vram: true、quantize: true 配合 qfloat8 或 3-bit TorchAO ARA \+ RAMTorch Layer Offload） 45 | 新世代 DiT 首發支援速度最快（Aug 2026 已達 11.6K stars）；內建 DOP 防遺忘機制與 zimage\_turbo\_training\_adapterV2；3-bit ARA 可將 20B Qwen-Image-Edit 壓至約 8–9 GB VRAM，代價是消耗 60GB+ RAM 且步速降至 \~10–12 s/step 32 |
| musubi-tuner (kohya-ss) | FLUX.2 \[dev\]/\[klein\]、Qwen-Image（含 2.1 預設腳本）、Z-Image、Wan 2.1/2.2、MiniMax-H3 5 | 專為 12–16GB DiT 設計（\--fp8\_base \--fp8\_scaled \+ \--blocks\_to\_swap \+ \--block\_swap\_h2d\_only） 5 | Frozen-base LoRA 專用 \--block\_swap\_h2d\_only 可省去多餘的 D2H 回寫（官方實測 RTX 3090 訓練 Qwen-Image 交換 40 blocks 可由 \~14s/sample 加速至 \~11s/sample，約 25% 提升）；全量微調搭配 block swap 時（如 Z-Image）須依 Issue \#889 改用 Adafactor \+ \--fused\_backward\_pass 5 |
| OneTrainer | SD1.5、SDXL、Pony V6、Illustrious 2 | 相容（混合精度與低 VRAM 卸載） 3 | 提供模組化 GUI/CLI，對 LoKr、DoRA 與遮罩損失（Masked Loss）支援良好；缺乏獨立 sm\_120 效能基準 2 |
| LoRA-Dataset-Coach | 跨架構資料集前處理檢驗 2 | 純 CPU/輕量分析（不進行 GPU 訓練） 2 | 輔助檢視長寬比分桶平衡度與標籤頻率分佈；缺乏公開基準評測資料 2 |

### **超參數最佳化與防過擬合、防畫風溢色策略**

在 16GB VRAM 限制下訓練原創角色與融合畫風 LoRA，首要設計準則是**分離訓練與推論合併**。若同時把新角色與混合畫風放進單一資料集訓練，角色觸發詞極易將特定背景配色與畫師筆觸吸納為不可拆分的整體（Style Bleed）；將「原創角色 LoRA」與「目標畫風融合 LoRA」拆開訓練，再於推論期以權重調整疊加（例如角色 0.8 疊加畫風 0.55），才能維持 IP 跨場景的泛用性  
2  
。結構選擇上，標準 **LoRA**（SDXL 建議 dim=32, alpha=16；DiT 建議 dim=16, alpha=16 或 16/8）在多權重疊加時最為安定；若訓練目標為高度複雜的多畫風融合或極易溢色的 Pony V6，可選用 **LoKr**（如 factor=8）縮減矩陣容量，或選用 **DoRA** 拆解權重方向與幅度以強化筆觸細膩度（代價為較高顯示記憶體與約多一成以上的單步耗時）  
2  
。  
優化器與架構專屬參數必須精準對應。AdamW8bit（SDXL 常用 UNet 1e-4、TE 2e-5；DiT 常用 1e-4–2e-4）省記憶體且最穩妥；Prodigy（learning\_rate=1.0、decouple=True、d\_coef=1.0–2.0）能免除學習率調參並在多概念資料集自動收斂，但優化器狀態佔用較大；Came 在部分 SDXL/Pony 社群配方中表現接近 Adam 且更節省記憶體；而若在 musubi-tuner 使用實驗性全微調與 Block Swap，則須配合 Adafactor 加上 \--fused\_backward\_pass（注意該選項會停用梯度累積）  
2  
。同時切記兩項專屬開關：NoobAI-XL v-pred 必須啟用 \--v\_parameterization、\--zero\_terminal\_snr 與 scale\_v\_pred\_loss\_like\_noise\_pred=True，否則生成的試驗圖會是一片灰霧空白  
29  
；Z-Image-Turbo 則必須透過 ai-toolkit 掛載 ostris/zimage\_turbo\_training\_adapterV2 並嚴守 lr=1e-4（過高學習率或漏掛 Adapter 會摧毀 8-step 蒸餾能力導致出圖模糊）  
38  
。  
防止過擬合與畫風溢色仰賴四道防線：第一，對純角色 LoRA 啟用 \--network\_train\_unet\_only（或在 SDXL 將 Text Encoder 學習率壓至 2e-5），避免文字編碼器把角色服裝污染給通用詞彙  
2  
；第二，為 SDXL 角色訓練準備 200–500 張同畫風通用類別正則化圖片（如 1girl, solo）以 1:1 比例參與訓練，或在 ai-toolkit 訓練 DiT 時開啟 **DOP（Differential Output Preservation）**（RunComfy 與 Ostris 文件提醒，若在 1024² 解析度觸及 VRAM 邊界，則應關閉 DOP 並改開 cache\_text\_embeddings 以釋放數 GB 文字編碼器顯存）  
2  
；第三，保持 caption\_tag\_dropout\_rate=0.15；第四，維持 alpha \= 0.5 × dim 限制低秩更新幅度  
3  
。以下為針對 RTX 5080 16GB 校準的四套具體推薦配方：

| 實戰推薦配方 | 適用模型與工具鏈 | 資料集規模與正則化 | 網路架構與精度最佳化 | 優化器與學習率設定 | Batch / 步數 / 解析度分桶 | 16GB VRAM 目標預算與備註 |
| :---- | :---- | :---- | :---- | :---- | :---- | :---- |
| 配方 A：Illustrious v2.0 原創角色 LoRA | Illustrious XL v2.0 STABLE \+ sd-scripts | 50–80 張多角度/表情圖 \+ 200–500 張通用 1girl 正則圖 2 | LoRA (dim=32, alpha=16)；bf16 \+ \--sdpa \+ \--network\_train\_unet\_only 1 | AdamW8bit (UNet 1e-4) 或 Prodigy (lr=1.0, d\_coef=2.0)；cosine\_with\_restarts 2 | Batch 1–2, GradAccum 1–2；2,000–2,500 steps（約 12–15 Epochs）；Bucket 512–1536 2 | 目標預算 9.5–12.0 GB 2 |
| 配方 B：NoobAI v-pred 多風格融合 LoRA / LoKr | NoobAI-XL v-pred \+ sd-scripts / OneTrainer | 30–50 張目標混合畫風圖（tag\_dropout=0.15，0 正則圖） 7 | LoKr (factor=8) 或 DoRA (dim=32, alpha=16)；必開 \--v\_parameterization \--zero\_terminal\_snr 2 | Prodigy (lr=1.0, d\_coef=1.0) 或 Came 2 | Batch 1, GradAccum 4；1,800–2,400 steps；1024×1024 分桶 7 | 目標預算 11.5–13.0 GB；僅限非商業研究 7 |
| 配方 C：FLUX.2 \[klein\] (4B/9B) 原創角色 / 風格 LoRA | FLUX.2 \[klein\] \+ musubi-tuner / ai-toolkit | 25–40 張高精度圖（Track B R9700 自然語言描述） 2 | LoRA (dim=16, alpha=16)；bf16 \+ \--fp8\_base \--fp8\_scaled \+ \--fp8\_text\_encoder \+ \--blocks\_to\_swap（含 \--block\_swap\_h2d\_only） 5 | AdamW8bit (lr=1e-4–2e-4)；\--timestep\_sampling flux2\_shift 7 | Batch 1, GradAccum 4；1,500–2,000 steps；Bucket \[512, 768, 1024\] 2 | 目標預算 13.5–15.0 GB（備註：FLUX 3 Image Klein 目前僅有推論文件，LoRA 訓練待上游工具驗證） 6 |
| 配方 D：Z-Image-Turbo (6B) / Qwen-Image 2.1 LoRA | Z-Image-Turbo (ai-toolkit) 或 Qwen-Image 2.1 (musubi-tuner) | 15–30 張高精度圖（Track B 描述） 38 | LoRA (dim=16, alpha=16)；Z-Image-Turbo 須掛 zimage\_turbo\_training\_adapterV2；Qwen-Image 可設 \--blocks\_to\_swap 45 \+ \--block\_swap\_h2d\_only \+ \--fp8\_base 5 | AdamW8bit (lr=1e-4)；OOM 改 Adafactor \+ cache\_text\_embeddings 38 | Batch 1, GradAccum 4；1,500–2,500 steps；768 為主桶、1024 為上限 38 | Qwen-Image 45-block swap 目標約 12 GB（須 64GB RAM 承載）；Z-Image-Turbo 目標 12–15.5 GB 35 |

### **隔離儲存規範與訓練執行指令範例**

以下示範在嚴格遵守 /mnt/c/ai\_models/ 唯讀隔離前提下，經由 gpu-lease 啟動 sd-scripts（Illustrious OC LoRA）與 musubi-tuner（FLUX.2 \[klein\] H2D-only Block Swap）之完整 CLI 指令（請將 \<ISOLATED\_WORK\_DIR\> 替換為本機非保護專案路徑）：

```sh
# 指令 1：Illustrious XL v2.0 STABLE 原創角色 LoRA（RTX 5080 sm_120 使用 --sdpa）
OUT_DIR="/mnt/c/ai_projects/lora-out/oc_aria_illustrious_v1"
mkdir -p "$OUT_DIR"

gpu-lease run --priority BATCH --vram 13G -- \
accelerate launch --num_cpu_threads_per_process=8 \
  /opt/sd-scripts/sdxl_train_network.py \
  --pretrained_model_name_or_path="/mnt/c/ai_models/illustrious_xl_v2.0_stable.safetensors" \
  --train_data_dir="/mnt/c/ai_projects/datasets/oc_aria/train" \
  --reg_data_dir="/mnt/c/ai_projects/datasets/reg_anime_1girl" \
  --output_dir="$OUT_DIR" \
  --output_name="oc_aria_illu_v1" \
  --save_model_as="safetensors" \
  --mixed_precision="bf16" --save_precision="bf16" \
  --network_module="networks.lora" \
  --network_dim=32 --network_alpha=16 \
  --network_train_unet_only \
  --optimizer_type="AdamW8bit" \
  --learning_rate=1e-4 --unet_lr=1e-4 \
  --lr_scheduler="cosine_with_restarts" --lr_scheduler_num_cycles=3 \
  --resolution="1024,1024" --enable_bucket --min_bucket_reso=512 --max_bucket_reso=1536 \
  --train_batch_size=2 --gradient_accumulation_steps=1 \
  --max_train_epochs=12 --save_every_n_epochs=1 \
  --caption_tag_dropout_rate=0.15 --min_snr_gamma=5.0 \
  --cache_latents --cache_latents_to_disk --gradient_checkpointing --sdpa

# 指令 2：FLUX.2 [klein] 透過 musubi-tuner 啟用 H2D-only Block Swap
OUT_KLEIN="/mnt/c/ai_projects/lora-out/oc_aria_flux2_klein_v1"
mkdir -p "$OUT_KLEIN"

gpu-lease run --priority BATCH --vram 15G -- \
accelerate launch --num_cpu_threads_per_process=8 --mixed_precision="bf16" \
  /opt/musubi-tuner/flux_2_train_network.py \
  --dit="/mnt/c/ai_models/flux2_klein_4b.safetensors" \
  --vae="/mnt/c/ai_models/ae.safetensors" \
  --text_encoder="/mnt/c/ai_models/mistral_3_00001.safetensors" \
  --model_version="klein" \
  --dataset_config="/mnt/c/ai_projects/configs/klein_oc_dataset.toml" \
  --output_dir="$OUT_KLEIN" \
  --network_module="networks.lora_flux_2" \
  --network_dim=16 --network_alpha=16 \
  --mixed_precision="bf16" --fp8_base --fp8_scaled --fp8_text_encoder \
  --timestep_sampling="flux2_shift" \
  --blocks_to_swap=12 --block_swap_h2d_only --block_swap_ring_size=2 \
  --gradient_checkpointing --sdpa --max_train_steps=1800 --save_every_n_epochs=2
```

### **自動化訓練後 Epoch 篩選與 R9700 VLM 盲測品管**

為了避免人工憑主觀挑選 Epoch 而漏掉過擬合或欠擬合徵兆，訓練完畢後應由自動化腳本串聯 RTX 5080 批次推論與 AMD R9700 VLM 盲測審查完成版本晉升  
2  
：

1. **固定矩陣標準化出圖**：透過 gpu-lease 在 BATCH 優先級下，對每個保留的 Epoch 權重以相同 Seed 與提示詞矩陣產出四格評估網格（正面中性 A-Pose、背面視角、動態半身動作、極端喜怒表情），確保唯一變數只有 Epoch 權重本身  
2. 2  
3. 。  
4. **客觀特徵距離與美學初篩**：以 DINOv2 計算各評估網格與原創角色基準圖的向量餘弦相似度作為經驗篩選指標（建議關注區間約 0.85–0.95：低於 0.85 往往代表角色特徵尚未收斂，接近 0.97 以上則須警覺構圖與背景複寫過擬合），並配合美學分類器分數先淘汰明顯失常的檢查點  
5. 3  
6. 。  
7. **R9700 VLM 盲測評分與唯讀掛載**：將通過初篩的候選網格連同基準參考圖送往 AMD R9700 :8082 上的 Qwen3.8-27B Vision API，隱藏檔名與 Epoch 編號執行盲測打分（身分一致性、畫風溢色抑制、肢體解剖正確性），最終自動對冠軍權重執行 chmod 444 設為唯讀並建立軟連結至工作區掛載點  
8. 2  
9. 。

```py
#!/usr/bin/env python3
import os, glob, json, base64, subprocess, requests

LORA_DIR = "/mnt/c/ai_projects/lora-out/oc_aria_illustrious_v1"
REF_SHEET = "/mnt/c/ai_projects/datasets/oc_aria/hero_ref.png"
ACTIVE_LINK = "/mnt/c/ai_projects/active_loras/oc_aria_best.safetensors"
VLM_URL = "http://127.0.0.1:8082/v1/chat/completions"

def encode_img(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")

ref_b64 = encode_img(REF_SHEET)
best_score, best_ckpt = -1.0, None

for ckpt in sorted(glob.glob(os.path.join(LORA_DIR, "*.safetensors"))):
    sample_grid = ckpt.replace(".safetensors", "_eval_grid.png")
    if not os.path.exists(sample_grid):
        continue
    payload = {
        "model": "qwen3.8-27b-vision",
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{ref_b64}"}},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encode_img(sample_grid)}"}},
                {"type": "text", "text": (
                    "Image 1 is the ground-truth OC reference sheet. Image 2 is a blind evaluation grid. "
                    "Rate 1.0-10.0 on: identity_consistency, style_bleed_avoidance, anatomical_correctness. "
                    "Output strict JSON only: "
                    "{\"identity_consistency\": float, \"style_bleed_avoidance\": float, \"anatomical_correctness\": float}"
                )}
            ]
        }],
        "temperature": 0.1
    }
    resp = requests.post(VLM_URL, json=payload, timeout=60).json()
    scores = json.loads(resp["choices"][0]["message"]["content"])
    weighted = (
        0.45 * scores["identity_consistency"]
        + 0.30 * scores["style_bleed_avoidance"]
        + 0.25 * scores["anatomical_correctness"]
    )
    print(f"{os.path.basename(ckpt)} -> {scores} | weighted={weighted:.2f}")
    if weighted > best_score:
        best_score, best_ckpt = weighted, ckpt

if best_ckpt:
    os.makedirs(os.path.dirname(ACTIVE_LINK), exist_ok=True)
    os.chmod(best_ckpt, 0o444)
    subprocess.run(["ln", "-sfn", best_ckpt, ACTIVE_LINK], check=True)
    print(f"Selected & symlinked (read-only): {best_ckpt} -> {ACTIVE_LINK}")
```

## **跨模態橋接：2048×2048 正交設定板對接 3D 與影片管線**

將 2D 訓練成果銜接至下游 Spoke B（3D 資產工廠）與 Spoke A（影片生成管線）時，最大的失敗來源往往並非下游模型本身，而是上游 2D 參考圖夾帶強烈透視變形、方向性地面陰影或前後視角服飾矛盾  
7  
。

### **正交四視圖與 2048×2048 參考板生成工作流**

1. **中性受控四視圖生成**：在 Illustrious XL v2.0 STABLE 上透過唯讀軟連結同時載入原創角色 LoRA（權重 0.8）與融合畫風 LoRA（權重 0.55），搭配 OpenPose 與 Lineart ControlNet 鎖定雙臂外展約 45 度的 A-Pose 站姿（有助於後續 3D 肩膀與腋下網格分割）；提示詞強調 character sheet, multiple views, front view, back view, left side view, right side view, A-pose, full body, neutral expression, flat lighting, solid white background, orthographic projection，並在負面提示詞排除 drop shadow, gradient shading, perspective tilt, dynamic pose, looking back  
2. 3  
3. 。  
4. **DiT 多參考圖局部一致化修補（選用步驟）**：若 SDXL 產出的背面髮飾或側面衣領出現細微對不上之處，可擷取結構最準確的正面全身圖，利用本地已安裝的 flux3-image-klein（或非商業內部測試情境下的 qwen\_image 2.1）以 Multi-Reference Editing 方式重新繪製背面或側面視角，強迫服飾紋理與比例維持一致  
5. 3  
6. 。  
7. **2048×2048 升頻與幾何基準線對齊**：先經由 Tile ControlNet／Ultimate SD Upscale 將原圖放大至 2048×2048，再以 Python OpenCV 切分為四張獨立視角圖，交由 BiRefNet-ToonOut 抽離純淨 Alpha 通道後，自動量測各視角前景遮罩的頭頂座標 Y\_min 與腳底接地線 Y\_max，進行等比例縮放與水平居中重置，最終組裝為嚴格正交對齊的 2048×2048 參考設定板與獨立 1024×1024 透明圖組（若下游須使用 TRELLIS.2，另須產出一張光線均勻的 **3/4 斜側面全身圖**）  
8. 3  
9. 。

### **對接 Spoke B（TRELLIS.2 / Pixal3D-MV 與 SkinTokens 自動綁骨）**

下游 3D 資產工廠的選型必須精準對應輸入視角限制與記憶體門檻。微軟研究院於 2025 年 12 月以 MIT 授權開源的 TRELLIS.2**（4B 參數 DiT）** 導入了無等值面場約束的 **O-Voxel** 稀疏體素表示法，能原生重建飄逸衣物、薄片與開放曲面並輸出包含 Base Color、Roughness、Metallic 與 Opacity 的 PBR .glb 模型  
54  
。然而導入 RTX 5080 16GB 時必須嚴守四項實務規則：第一，TRELLIS.2 官方參考版要求 **24 GB VRAM**（H100 實測 512³ 約 3 秒、1024³ 約 17 秒、1536³ 約 60 秒）且警告不可直接在 16GB 卡自架標準環境，但在 16GB 消費卡上可改走 **ComfyUI 原生整合（v0.34.0 起內建免編譯 CUDA 擴充的** int8 **權重）** 執行（另有 Reddit 社群回報第三方的極限低 VRAM 改版甚至能於 8GB RTX 3060 執行）  
53  
；第二，TRELLIS.2 僅支援**單張影像轉 3D**，官方特別警告直接餵入正正面照片容易導致背面幾何與貼圖失準，因此必須改餵光線明確的 **3/4 斜側面全身照**；若要直接吃入前述對齊完成的 front/back/left/right 正交四視圖，則應分派給系統架構中支援多視角輸入的 Pixal3D-MV（註：現有公開來源尚未收錄 Pixal3D-MV 的官方 CLI 參數或 16GB 實測耗時數據，工作站設定目標約在 14 GB 內完成）  
3  
；第三，TRELLIS.2 匯出的 .glb 預設為 **OPAQUE 模式**（雖然透明資訊已寫入貼圖 Alpha 通道，須於 Blender 手動將 Alpha 接回 Opacity 節點），且預設網格高達約 100 萬三角面而不含骨架，須先在 Blender 執行減面（decimation）與拓樸整理  
53  
；第四，TRELLIS.2 所依賴的 nvdiffrast 與 nvdiffrec 渲染相依套件帶有非商業研究評估限制，正式商用產線須先行確認授權替換方案  
55  
。  
完成減面後的靜態 .glb 網格，可直接送入 VAST-AI-Research 開源的 SkinTokens**（**TokenRig **\+** FSQ-CVAE**）** 執行自動骨架生成與蒙皮權重預測  
11  
。依據官方文件，SkinTokens 將骨架預測與蒙皮權重整合為單一自回歸序列，相較現有基線在官方測試中提升了 98%–133% 蒙皮準確度與 17%–22% 骨骼預測精度，能大幅減少裙襬與手臂等斷開元件之間的權重滲漏；其推論最低門檻為 **14 GB 以上 NVIDIA GPU VRAM**（並明定 torch==2.7.0+cu128），剛好與 RTX 5080 16GB 相符，匯入 Blender 轉為 .vrm 前僅須依官方指引移除 glTF\_not\_exported 節點即可  
11  
。

```sh
# Spoke B：以 Blender 減面後呼叫 SkinTokens (官方需求 >=14GB VRAM, torch 2.7.0+cu128)
OUT_3D="/mnt/c/ai_projects/3d_assets/oc_aria"
mkdir -p "$OUT_3D"

# 1. 前置步驟：透過 ComfyUI (TRELLIS.2 int8 + 3/4 視角) 或 Pixal3D-MV (4 視角) 產出 raw.glb
#    並以無頭 Blender 執行減面與連結 Base Color Alpha 至 Opacity

# 2. SkinTokens 自動綁骨與蒙皮權重預測
gpu-lease run --priority BATCH --vram 15G -- \
  python3 /opt/SkinTokens/infer.py \
    --input "${OUT_3D}/oc_aria_decimated.glb" \
    --output "${OUT_3D}/oc_aria_rigged.glb"
```

### **對接 Spoke A（MiniMax H3 Ref2VA 與 Wan 2.2 角色動畫替換）**

在動畫生成支線（Spoke A）中，前述切分出的高解析度單視角與表情板將作為跨幀角色一致性的多模態錨點  
2  
。若對接 MiniMax H3-Base Ref2VA，依據其官方規格可同時輸入最多 **9 張參考圖像**（恰好容納正面、背面、左右側面、3/4 視角及四組表情特寫）、3 段參考影片與 3 段音訊（混合素材上限 12 個），能大幅抑制角色轉身或大動作運鏡時的服裝崩壞（註：現有資料僅包含其輸入規格與 musubi-tuner 支援記載，無本地 16GB 實測 VRAM 基準）  
51  
。若要在本地 RTX 5080 16GB 上直接以開源模型驅動角色動畫或進行影片主角替換，則可選用 Wan2.2-Animate-14B（原生支援模仿參考影片動作的 animation mode 與替換影片主角的 replacement mode）  
61  
。由於 14B 參數模型無法直接常駐 16GB 顯示記憶體，實務上須透過 ComfyUI 工作流開啟 **BF16/FP8 權重、Sage Attention 與約 25 個 Block 的 CPU Block Swap**（善用本機 64GB DDR5 RAM 作為卸載緩衝），並固定交由 gpu-lease BATCH 佇列離線渲染輸出連貫影片  
62  
。

## **雙卡 VRAM 預算配置總表與工作站安全部署檢核**

透過將視覺計算與語言推理嚴格拆分至 RTX 5080 16GB 與 AMD R9700 32GB，並結合 64GB DDR5 RAM 作為 DiT 訓練與影片模型的 Block Swap 緩衝，整體產線可在無顯存競爭的情況下穩定運行  
2  
。下表彙整全流程各階段的硬體排程與記憶體預算基準：

| 管線作業階段 | 執行卡與 gpu-lease 層級 | 核心記憶體最佳化手段 | 公開基準實測 / 工作站目標預算 |
| :---- | :---- | :---- | :---- |
| 資料集去重、SAM 3 與 ToonOut 裁切 | RTX 5080 16GB（BATCH） | DINOv2-vits14 \+ ToonOut 1024² 批次處理 7 | 工作站預算 \~8.0–10.0 GB VRAM（無獨立實測） |
| Track B 自然語言打標與 VLM 盲測 | AMD R9700 32GB（常駐 :8080/:8082） | Qwen3.8-27B Vision 常駐服務 2 | 工作站規劃 \~22.6 GB VRAM（R9700）；**0 GB** 佔用 RTX 5080 3 |
| Illustrious / NoobAI / Pony LoRA 訓練 | RTX 5080 16GB（BATCH） | bf16、\--sdpa、AdamW8bit、\--cache\_latents\_to\_disk 1 | 工作站目標預算 9.5–13.0 GB VRAM 2 |
| FLUX.2 / Qwen-Image / Z-Image LoRA 訓練 | RTX 5080 16GB（BATCH） | musubi-tuner \--fp8\_base \--fp8\_scaled、\--blocks\_to\_swap 45 \+ H2D-only；或 ai-toolkit qfloat8/3-bit ARA 5 | musubi-tuner Qwen-Image 45-block swap 官方目標 \~12 GB VRAM；ai-toolkit 3-bit ARA \+ offload 實務可降至 \~8–9 GB VRAM（須 60GB+ DDR5 RAM）；Z-Image-Turbo 最低 12 GB、建議 16GB+ 35 |
| FLUX 3 Image Klein 與 Qwen-Image 2.1 推論 | RTX 5080 16GB（HIGH / INTERACTIVE） | FLUX 3 NVFP4/FP8/GGUF；Qwen 2.1 文字編碼器逐層卸載 3 | Qwen-Image 2.1 於 16GB RTX 5070 Ti 社群實測峰值 \~13.9 GB（1024²）；FLUX 3 Klein GGUF Q4 於 8GB 卡卸載實測 4.5–5.6 GB，FP8 工作站預算 7.5–11.0 GB 3 |
| Spoke B 3D 生成與 SkinTokens 綁骨 | RTX 5080 16GB（BATCH） | ComfyUI TRELLIS.2 int8（或 Pixal3D-MV 低記憶體模式）；SkinTokens 獨立執行 3 | SkinTokens 官方要求 **≥14 GB VRAM** 11 ；TRELLIS.2 官方原版 24 GB（ComfyUI int8 適配消費級卡）；Pixal3D-MV 目標預算 \~14 GB 3 |
| Spoke A Wan2.2-Animate-14B 角色替換 | RTX 5080 16GB（BATCH） | Sage Attention \+ 約 25 blocks CPU Block Swap 62 | 目標預算 \~14.5–15.5 GB VRAM \+ 40GB+ DDR5 RAM（依低 VRAM 工作流指南配置） 62 |

在工作站正式執行自動化管線前，工程師應例行確認下列四項安全部署檢核條件：

1. **不可變模型倉儲與唯讀隔離檢核**：確認所有訓練輸出目錄與中繼快取皆位於獨立專案路徑（如 /mnt/c/ai\_projects/lora-out/），絕對禁止觸碰或寫入已設定 chattr \+i 之 /mnt/c/ai\_models/ 目錄，且經由 VLM 篩選勝出的最終 LoRA 權重須先設定 chmod 444 再以軟連結掛載  
2. 1  
3. 。  
4. **Blackwell** sm\_120 **環境與** SDPA **檢核**：啟動任務前確認虛擬環境內的 PyTorch 支援 sm\_120（CUDA 12.8/13），並檢查所有 sd-scripts 與 musubi-tuner 命令列皆已掛入 \--sdpa 以避開 Windows Blackwell 的 xformers 衝突  
5. 9  
6. 。  
7. **資源排程與虛擬記憶體緩衝檢核**：確保每支存取 RTX 5080 的擷取、訓練、3D 與影片任務皆納入 gpu-lease run 排程管制以保障高優先級互動權限；在執行 ai-toolkit QFloat8 量化或 musubi-tuner 45-block swap 前，先核實 64GB DDR5 RAM 餘裕與 Windows 系統分頁檔容量，防範 c10.dll 存取違規  
8. 2  
9. 。  
10. **授權合規資料夾標記檢核**：所有基於 NoobAI-XL 或 Qwen-Image 2.1 衍生的測試權重與透明圖層素材，一律於輸出路徑標註 \[NC-RESEARCH-ONLY\]，與可投入商業專案的 Illustrious XL v2.0、FLUX.2 \[klein\] 4B、Z-Image 及符合年營收條件之 FLUX 3 Image Klein / Pony V7 資產完全隔離  
11. 4  
12. 。

#### **Works cited**

1. [https\://drive.google.com/open?id=16U3AyU6yVrEWTyzU2qdmPVOmPj28dGtiTNG9sqW9bwE](https://drive.google.com/open?id=16U3AyU6yVrEWTyzU2qdmPVOmPj28dGtiTNG9sqW9bwE)  
2. [https\://drive.google.com/open?id=1ZTKoGLV8x4qJNsrqIwv7-9lPoAq3i\_qn3Awrtqm4j5g](https://drive.google.com/open?id=1ZTKoGLV8x4qJNsrqIwv7-9lPoAq3i_qn3Awrtqm4j5g)  
3. [https\://drive.google.com/open?id=1AcpRgWPBoVMW3oHHFBYZ1NVO0ExXxAjsOZ8LrngPwE8](https://drive.google.com/open?id=1AcpRgWPBoVMW3oHHFBYZ1NVO0ExXxAjsOZ8LrngPwE8)  
4. Illustrious XL: Versions, Best Model & Settings (2026) \- Kenerate AI, [https\://kenerateai.com/blogs/what-is-illustrious-xl](https://kenerateai.com/blogs/what-is-illustrious-xl)  
5. musubi-tuner/docs/block\_swap.md at main \- GitHub, [https\://github.com/kohya-ss/musubi-tuner/blob/main/docs/block\_swap.md](https://github.com/kohya-ss/musubi-tuner/blob/main/docs/block_swap.md)  
6. Qwen-Image-2.1 vs FLUX 3 Image vs Nano Banana 2.1：本地、多圖, [https\://yololab.net/archives/qwen-image-2-1-vs-flux-2-nano-banana-2](https://yololab.net/archives/qwen-image-2-1-vs-flux-2-nano-banana-2)  
7. [https\://drive.google.com/open?id=13Mpk1E7wWxE8RmT4upZiDowrqQW7qPvF0zda7dclZPU](https://drive.google.com/open?id=13Mpk1E7wWxE8RmT4upZiDowrqQW7qPvF0zda7dclZPU)  
8. joelseytre/toonout \- Hugging Face, [https\://huggingface.co/joelseytre/toonout](https://huggingface.co/joelseytre/toonout)  
9. Crash: CUDA error (C:/a/xformers/xformers/third\_party/flash ... \- GitHub, [https\://github.com/Comfy-Org/ComfyUI/issues/9116](https://github.com/Comfy-Org/ComfyUI/issues/9116)  
10. Guides: short answers about renting GPUs \- CloudGPU, [https\://cloudgpu.app/guides](https://cloudgpu.app/guides)  
11. SkinTokens: A Learned Compact Representation for Unified, [https\://github.com/VAST-AI-Research/SkinTokens](https://github.com/VAST-AI-Research/SkinTokens)  
12. Best Anime Checkpoints (2026): Illustrious, NoobAI, Anima, Pony, [https\://insiderllm.com/guides/best-anime-stylized-checkpoints-local-image-generation/](https://insiderllm.com/guides/best-anime-stylized-checkpoints-local-image-generation/)  
13. Pony V7 base \- v7.0 \| Pony Diffusion V7 Checkpoint \| Civitai, [https\://civitai.com/models/1901521/pony-v7-base](https://civitai.com/models/1901521/pony-v7-base)  
14. FLUX GPU Requirements: VRAM for Image Generation, [https\://eurokommerz.at/blog/image-generation-flux-gpu-requirements/](https://eurokommerz.at/blog/image-generation-flux-gpu-requirements/)  
15. Qwen-Image-2.1：原生透明圖、33GB 與非商用授權（2026）, [https\://www\.alphalab.site/qwen-image-2-1-native-transparency](https://www.alphalab.site/qwen-image-2-1-native-transparency)  
16. Z-Image Review: Model, License, Setup & Turbo Comparison, [https\://www\.therundown.ai/tools/z-image](https://www.therundown.ai/tools/z-image)  
17. Qwen Image 2.1 評測：本地VRAM、授權條款與實測表現 \- AIReiter, [https\://aireiter.com/tw/blog/qwen-image-2-1-review-tested-local-vram-license](https://aireiter.com/tw/blog/qwen-image-2-1-review-tested-local-vram-license)  
18. Best Anime Stylized Checkpoints Local Image Generation \- Scribd, [https\://www\.scribd.com/document/1074682358/Best-Anime-Stylized-Checkpoints-Local-Image-Generation](https://www.scribd.com/document/1074682358/Best-Anime-Stylized-Checkpoints-Local-Image-Generation)  
19. Illustrious \- Learn AI, [https\://ai.miraheze.org/wiki/Illustrious](https://ai.miraheze.org/wiki/Illustrious)  
20. ChromaYume NoobAI-XL (NAI-XL) \- v4.0 \- Civitai, [https\://civitai.com/models/1330192/chromayume-noobai-xl-nai-xl](https://civitai.com/models/1330192/chromayume-noobai-xl-nai-xl)  
21. Calico Cat Tower v2.0 (v-pred) for Illustrious \| CivArchive, [https\://civarchive.com/models/1294336?modelVersionId=1909091](https://civarchive.com/models/1294336?modelVersionId=1909091)  
22. Pony V7 is coming, here's some improvements over V6\! \- Reddit, [https\://www\.reddit.com/r/StableDiffusion/comments/1jm7ukk/pony\_v7\_is\_coming\_heres\_some\_improvements\_over\_v6/](https://www.reddit.com/r/StableDiffusion/comments/1jm7ukk/pony_v7_is_coming_heres_some_improvements_over_v6/)  
23. Best Stable Diffusion Models 2026: Top 6 \+ Emerging Options, [https\://checkthat.ai/answers/what-are-the-best-stable-diffusion-models](https://checkthat.ai/answers/what-are-the-best-stable-diffusion-models)  
24. 与Qwen Image 2.1 同赛道的性价比生图和编辑模型，到底应该选谁？, [https\://www\.youtube.com/watch?v=6SGFZcGfIbY](https://www.youtube.com/watch?v=6SGFZcGfIbY)  
25. Qwen-Image 2.1 VRAM requirements and size \- GPU Partner, [https\://www\.gpupartner.com/tools/vram-calculator/qwen-image-2-1](https://www.gpupartner.com/tools/vram-calculator/qwen-image-2-1)  
26. Qwen-Image-2.1: Compact, Efficient, and Unified Image Creation, [https\://qwen.ai/blog?id=qwen-image-2.1](https://qwen.ai/blog?id=qwen-image-2.1)  
27. note4yaoo/lib-ai-app-community-gen-image.md at main \- GitHub, [https\://github.com/uptonking/note4yaoo/blob/main/lib-ai-app-community-gen-image.md](https://github.com/uptonking/note4yaoo/blob/main/lib-ai-app-community-gen-image.md)  
28. Z-Image Turbo \| Efficient 6B Parameter AI Image Generator, [https\://zimage-ai.com/](https://zimage-ai.com/)  
29. SDXL Model Selection \| hollowstrawberry/kohya-colab \- DeepWiki, [https\://deepwiki.com/hollowstrawberry/kohya-colab/3.1.1-sdxl-model-selection](https://deepwiki.com/hollowstrawberry/kohya-colab/3.1.1-sdxl-model-selection)  
30. Anime LoRA Dataset: WD14, Danbooru & Pony Tags, [https\://loradataset.com/blog/anime-lora-dataset-wd14-danbooru-pony](https://loradataset.com/blog/anime-lora-dataset-wd14-danbooru-pony)  
31. FLUX.2 \- kohya-ss/musubi-tuner \- GitHub, [https\://github.com/kohya-ss/musubi-tuner/blob/main/docs/flux\_2.md](https://github.com/kohya-ss/musubi-tuner/blob/main/docs/flux_2.md)  
32. AI-Toolkit LoRA Training: FLUX.2, Z-Image & Qwen-Image, [https\://localaimaster.com/blog/ai-toolkit-lora-training-guide](https://localaimaster.com/blog/ai-toolkit-lora-training-guide)  
33. Qwen-Image-2.1 vs FLUX 3 Image Klein: a real 8 GB laptop test, [https\://ailocalabs.com/recipes/qwen-image-vs-flux-3-klein/](https://ailocalabs.com/recipes/qwen-image-vs-flux-3-klein/)  
34. GitHub \- sdbds/musubi-tuner-scripts, [https\://github.com/sdbds/musubi-tuner-scripts](https://github.com/sdbds/musubi-tuner-scripts)  
35. musubi-tuner/docs/qwen\_image.md at main \- GitHub, [https\://github.com/kohya-ss/musubi-tuner/blob/main/docs/qwen\_image.md](https://github.com/kohya-ss/musubi-tuner/blob/main/docs/qwen_image.md)  
36. Z-Image Turbo VRAM Requirements — ComfyUI and Diffusers, [https\://willitrunai.com/image-models/z-image-turbo](https://willitrunai.com/image-models/z-image-turbo)  
37. Fast AI Image Generation & LoRA Training \- DEV Community, [https\://dev.to/czmilo/z-image-turbo-complete-guide-2025-fast-ai-image-generation-lora-training-1013](https://dev.to/czmilo/z-image-turbo-complete-guide-2025-fast-ai-image-generation-lora-training-1013)  
38. Z-Image Turbo LoRA Training Guide, [https\://z-image-turbo.com/lora-training](https://z-image-turbo.com/lora-training)  
39. Z-Image Turbo LoRA Training: Complete Guide with De-Distillation, [https\://zimageturbo.com/tw/blog/z-image-lora-training-guide](https://zimageturbo.com/tw/blog/z-image-lora-training-guide)  
40. Z Image Turbo: Image Generation API and Pricing \| HIPS, [https\://hips.com/inference/models/z-image-turbo-6.2b](https://hips.com/inference/models/z-image-turbo-6.2b)  
41. birefnet-toonout \- GitHub, [https\://github.com/sprited-ai/birefnet-toonout](https://github.com/sprited-ai/birefnet-toonout)  
42. SAM 3 \- Meta AI, [https\://ai.meta.com/research/sam3/](https://ai.meta.com/research/sam3/)  
43. SAM 3 與SAM 3D 全解析：跨越2D、3D 與語意的視覺AI 新時代, [https\://learn.build-school.com/sam-3-sam-3d-visual-ai-new-era-2d-3d-semantic/](https://learn.build-school.com/sam-3-sam-3d-visual-ai-new-era-2d-3d-semantic/)  
44. Fine-tuned Background-Removal for Anime Characters \- Moonlight, [https\://www\.themoonlight.io/en/review/toonout-fine-tuned-background-removal-for-anime-characters](https://www.themoonlight.io/en/review/toonout-fine-tuned-background-removal-for-anime-characters)  
45. Qwen-Image-Edit \- Ostris, [https\://ostris.com/docs/ai-toolkit/models/qwen-image-edit](https://ostris.com/docs/ai-toolkit/models/qwen-image-edit)  
46. CUDA & PyTorch Environments for Every AI Project \- DEV Community, [https\://dev.to/vishva\_ram/the-complete-guide-to-runpod-templates-cuda-pytorch-environments-for-every-ai-project-4i94](https://dev.to/vishva_ram/the-complete-guide-to-runpod-templates-cuda-pytorch-environments-for-every-ai-project-4i94)  
47. Stuck at Quantizing Qwen 3 when training Flux2 Klein Base 9B \#799, [https\://github.com/ostris/ai-toolkit/issues/799](https://github.com/ostris/ai-toolkit/issues/799)  
48. Block Swap (CPU Offloading) / ブロックスワップ（CPUオフロード）, [https\://github.com/kohya-ss/sd-scripts/blob/main/docs/block\_swap.md](https://github.com/kohya-ss/sd-scripts/blob/main/docs/block_swap.md)  
49. Add Support for V-Prediction SDXL Model in LoRA Training · Issue, [https\://github.com/kohya-ss/sd-scripts/issues/1772](https://github.com/kohya-ss/sd-scripts/issues/1772)  
50. Qwen-Image-Edit-2509 LoRA Training with AI Toolkit \- RunComfy, [https\://www\.runcomfy.com/trainer/ai-toolkit/qwen-image-edit-2509-lora-training](https://www.runcomfy.com/trainer/ai-toolkit/qwen-image-edit-2509-lora-training)  
51. musubi-tuner/README.ja.md at main \- GitHub, [https\://github.com/kohya-ss/musubi-tuner/blob/main/README.ja.md](https://github.com/kohya-ss/musubi-tuner/blob/main/README.ja.md)  
52. Z-Image Base Block Swap error Expected all tensors to be ... \- GitHub, [https\://github.com/kohya-ss/musubi-tuner/issues/889](https://github.com/kohya-ss/musubi-tuner/issues/889)  
53. TRELLIS 2: Microsoft's Open Image to 3D Model \- SupaVoxel, [https\://supavoxel.com/models/trellis-2](https://supavoxel.com/models/trellis-2)  
54. 微軟TRELLIS 2：單張照片3 秒生成3D 模型的新時代！最受矚目的, [https\://www\.cadch.com.tw/modules/news/article.php?storyid=302](https://www.cadch.com.tw/modules/news/article.php?storyid=302)  
55. microsoft/TRELLIS.2: Native and Compact Structured Latents for 3D, [https\://github.com/microsoft/trellis.2](https://github.com/microsoft/trellis.2)  
56. TRELLIS.2：微软4B 参数图像转3D 生成模型，引入原生O-Voxel 表示, [https\://blog.mushroom.cv/blog/microsoft-trellis2-native-3d-generation-o-voxel-pbr/](https://blog.mushroom.cv/blog/microsoft-trellis2-native-3d-generation-o-voxel-pbr/)  
57. Meshy vs Trellis 2: Best AI 3D Model Generator in 2026, [https\://www\.meshy.ai/compare/meshy-vs-trellis-2](https://www.meshy.ai/compare/meshy-vs-trellis-2)  
58. What Microsoft Changed, and How to Run TRELLIS 2 Free \| TripoSR, [https\://triposr.org/blog/trellis-2-vs-trellis](https://triposr.org/blog/trellis-2-vs-trellis)  
59. I made a free Claude Code plugin that turns pictures into rigged, [https\://www\.reddit.com/r/ClaudeAI/comments/1yfn7eu/i\_made\_a\_free\_claude\_code\_plugin\_that\_turns/](https://www.reddit.com/r/ClaudeAI/comments/1yfn7eu/i_made_a_free_claude_code_plugin_that_turns/)  
60. MiniMax H3 vs Wan 3.0 完整比較｜2026 AI 影片生成教學、2K, [https\://jamespolik.pixnet.net/blog/posts/934232822513489907](https://jamespolik.pixnet.net/blog/posts/934232822513489907)  
61. Wan-AI/Wan2.2-Animate-14B \- Hugging Face, [https\://huggingface.co/Wan-AI/Wan2.2-Animate-14B](https://huggingface.co/Wan-AI/Wan2.2-Animate-14B)  
62. Replace Any Character in a Video Using AI — Wan 2.2 Animate, [https\://www\.youtube.com/watch?v=Ge6kihryp8c](https://www.youtube.com/watch?v=Ge6kihryp8c)