# 我想要請你詳細分析 目前在網路上很常常看到很多ai惡搞影片 特別像是 這次黃任勳的風波很多人 就 做影片 或是把有些影片的主角換成他 也看到 有人把政治人物 換成 某個劇的角色 或是自創劇 或不論如何

**Created:** 12/10/2026 12:59:26  
**Updated:** 12/13/2026 14:28:05  
**Exported:** 12/13/2026 14:37:24  
**Link:** [https://gemini.google.com/u/2/app/82b144b510657e86](https://gemini.google.com/u/2/app/82b144b510657e86)  

## User:

> 12/10/2026 12:59:26

我想要請你詳細分析 目前在網路上很常常看到很多ai惡搞影片 特別像是 這次黃任勳的風波很多人 就 做影片 或是把有些影片的主角換成他 也看到 有人把政治人物 換成 某個劇的角色 或是自創劇 或不論如何就是角色基本上看起來可能聲音也是 就是原本的人物 其他還有很多 也是某人的聲音唱歌等等 或者我看到 有那種動畫角色 可以跟你聊天 聲音音色聽起來就像是那個角色 而且你可以跟他語音對話等 他也會有對應的動作反應 就像是ai虛擬聊天夥伴那樣。那我想了解的是 是不是這一些技術及應用在目前來講非常普及 而且應用廣泛 而且網路上很多相關付費工具軟體 等創作這一些 我想要你研究的是 如果完全以本地可以運行的 也就是那種開源的來說 是不是現在相關的模型技術也不遜色 可能沒像是網路上的那樣厲害 但依然能做到 而且品質也還行 因為我很希望是這樣 後續我也想自己研究開發這類的東西 讓我自己來玩使用 這是做得到的嗎

## Gemini:

> 12/10/2026 12:59:26 · 4 Hydrogen High

> **Thinking steps**
>
> **Evaluated real time AI avatar capabilities**
>
> Assessed the rapid rise of interactive AI avatars and voice cloning technologies, noting how recent public demonstrations showcase increasingly seamless real-time conversation and video generation capabilities across social platforms.
>
> **Analyzed local open source avatar stacks**
>
> Compared open source local alternatives like FaceFusion, LivePortrait, GPT-SoVITS, and RVC against commercial platforms, determining that local open source stacks successfully achieve comparable quality while offering greater creative freedom and fewer content restrictions for users wanting to run pipelines locally.
>
> **Analyzed local streaming setups**
>
> Evaluated Open-LLM-VTuber capabilities for offline deployments, focusing on Cubism 5 Live2D integration, Ollama or vLLM backends, Faster-Whisper audio processing, and GPT-SoVITS voice synthesis for interactive virtual characters.
>
> **Compared commercial and local media tools**
>
> Evaluated unconstrained local open-source models against cloud platforms for video generation and face swapping, noting that local setups bypass content moderation filters while matching commercial quality.
>
> **Calculated hardware VRAM requirements**
>
> Assessed NVIDIA hardware thresholds, establishing that 8GB to 12GB VRAM handles localized voice cloning and interactive partners while 16GB to 24GB VRAM enables video generation models.

**完全做得到，而且在「惡搞二創、名人／動漫角色還原、即時互動虛擬夥伴」這類應用上，本地開源方案的實際可玩性甚至超越付費商業軟體。** [Mago](https://www.mago.studio/open-source-ai-video-generator#:~:text=What%20is%20an%20open%20source%20AI%20video,interface%3A%20the%20thing%20you%20actually%20work%20in.)

目前網路上爆紅的 AI 惡搞影片（如黃仁勳或政治人物換臉、迷因配音、AI 翻唱）與即時語音虛擬角色，技術確實已經高度普及。雖然商業雲端工具（如 Kling、Runway、HeyGen、ElevenLabs、Suno）操作門檻低、畫質極高，但它們都內建了嚴格的**安全審查護欄（Guardrails）**——只要偵測到政治人物、公眾人物或受版權保護的動漫角色，系統通常會直接阻擋生成。 [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=%F0%9F%8C%8D%20TTS%20translation%20support%20%28e.g.%2C%20chat%20in,cpp%2C%20Whisper%2C%20Groq%20Whisper%2C%20Azure%20ASR%2C%20etc.)

相比之下，**本地開源模型完全沒有審查限制**，支援模組化自由組裝、零訂閱費用，且經過這兩年的快速演進，開源模型的生成品質已經達到準商業水準。 [Mago](https://www.mago.studio/open-source-ai-video-generator#:~:text=What%20is%20an%20open%20source%20AI%20video,interface%3A%20the%20thing%20you%20actually%20work%20in.)

---

### 一、 四大熱門應用的「本地開源技術地圖」

想在自己的電腦上重現網路上的各種效果，可以將技術拆解為四個模組來研究：

#### 1. 影片換臉與表情驅動（人物替換惡搞）
* **單張照片快速換臉：** **FaceFusion**、**Rope**。只需要目標人物（例如某位名人）的一張清晰正面照，就能將整段電影或迷因影片的主角臉部替換掉，支援本地 GPU 加速、遮罩微調與畫質修復。
* **高精度訓練換臉：** **DeepFaceLab**。若要做到光影、側臉角度幾乎無破綻的影視級效果，可在本地收集目標人物數百張不同角度的素材進行模型訓練。
* **表情與動作遷移：** **LivePortrait**。只需一段真人錄製的表情影片，就能把眨眼、挑眉、轉頭等微表情精準「套用」到靜態照片或二次元動漫頭像上，速度極快。

#### 2. 對嘴配音與自創劇情（讓角色開口演戲）
* **精準對嘴（Lip-Sync）：**
  * **LatentSync 1.6：** 基於擴散模型架構，能根據輸入的音訊重新生成嘴部與下巴細節，對嘴精準度與清晰度極高。 [LTX](https://ltx.io/blog/open-source-lip-sync-models#:~:text=MuseTalk%20has%20the%20most%20permissive%20license%20here%3A,from%20single%2Dframe%20generation.%20*%20%234%20LatentSync%201.6.)
  * **MuseTalk：** 主打即時性（在中高階顯卡上可達 30fps 以上），非常適合拿來做即時互動對話的嘴型同步。 [LTX](https://ltx.io/blog/open-source-lip-sync-models#:~:text=MuseTalk%2C%20from%20Tencent%20Music's%20Lyra%20Lab%2C%20runs,model%20available%20for%20any%20purpose%2C%20even%20commercially.)
  * **EchoMimicV3 / Hallo3：** 適合較長片段的肖像動畫，能根據聲音情緒自動帶動自然的頭部晃動與神態，避免「只有嘴巴在動」的僵硬感。 [SadTalker](https://sadtalker.ai/open-source-lip-sync-models#:~:text=Input%3A%20Square%20photo%20%2B%20WAV%20audio.%20Watch,frames.%20GitHub%20repo%3A%20antgroup%2Fechomimic_v3.%20*%207.%20V%2DExpress.) [Pixazo AI](https://www.pixazo.ai/blog/best-open-source-ai-lip-sync-models#:~:text=Hallo3%20uses%20a%20temporal%2Dconsistency%20module%20that%20keeps,high%20resolution.%20*%20Handles%20head%20movement%20gracefully.)
* **自創劇情／圖生影片：** **Wan 2.2**、**LTX-2.5**。這是目前本地開源影片生成的主力模型，搭配節點式介面 **ComfyUI**，可實現「給一張角色圖 + 一段台詞音訊/提示詞，直接生成動態演出短片」的效果。 [LTX](https://ltx.io/blog/open-source-lip-sync-models#:~:text=LTX%20Dub%2DIt%20is%20validated%20on%20LTX%2D2.3%2C%20and,audio%2Dto%2Dvideo.%20LTX%2D2.5%20generates%20the%20talking%20head%20itself.)

#### 3. 聲音克隆與 AI 翻唱（還原特定角色音色）
* **語音克隆（TTS）：** [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=%F0%9F%94%8A%20Text%2Dto%2DSpeech%20%28TTS%29%3A%20sherpa%2Donnx%2C%20pyttsx3%2C%20MeloTTS%2C%20Coqui%2DTTS%2C,AI%20companion's%20persona%20by%20modifying%20the%20Prompt.)
  * **GPT-SoVITS：** 中文與日文動漫角色音色克隆的首選工具。 [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=%F0%9F%8E%99%EF%B8%8F%20Automatic%20Speech%20Recognition%20%28ASR%29%3A%20sherpa%2Donnx%2C%20FunASR%2C,file%20modifications%2C%20without%20delving%20into%20the%20code.) 只要截取目標角色 **5 秒鐘** 的乾淨語音，就能進行零樣本（Zero-shot）或微調訓練，生成帶有語氣起伏的台詞。
  * **CosyVoice / Fish Speech：** 推理延遲極低，對中文語氣、停頓與台灣口音的還原度非常自然，適合用在即時語音聊天。 [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=%F0%9F%8E%99%EF%B8%8F%20Automatic%20Speech%20Recognition%20%28ASR%29%3A%20sherpa%2Donnx%2C%20FunASR%2C,file%20modifications%2C%20without%20delving%20into%20the%20code.)
* **AI 翻唱（SVC）：** **RVC（Retrieval-based Voice Conversion）**。網路上絕大多數「某某人翻唱周杰倫／動漫歌」都是用它製作的。先用人聲分離工具（如 UVR5）把歌曲的原唱與伴奏分開，再用 RVC 把原唱聲音轉換成目標人物音色即可。

#### 4. 即時互動 AI 虛擬夥伴（語音聊天 + 動作反應）
你看到的「能聽懂你說話、用特定角色聲音回覆、同時會有表情與動作反應」的 AI 夥伴，本質上是四個開源模組的串接。目前已有成熟的開源整合框架如 **Open-LLM-VTuber**，支援完全離線運行與透明背景桌面寵物模式： [Open LLM Vtuber](https://open-llm-vtuber.github.io/docs/intro/#:~:text=%E9%A1%B9%E7%9B%AE%E7%AE%80%E4%BB%8B%20%E5%B8%B8%E8%A7%81%E9%97%AE%E9%A2%98%E6%96%87%E6%A1%A3%20%E6%9C%AC%E9%A1%B9%E7%9B%AE%E4%BB%8D%E5%A4%84%E4%BA%8E%E6%97%A9%E6%9C%9F%E9%98%B6%E6%AE%B5%EF%BC%8C%E7%9B%AE%E5%89%8D%E6%AD%A3%E5%9C%A8%E7%A7%AF%E6%9E%81%E5%BC%80%E5%8F%91%E4%B8%AD%E3%80%82%20Open%2DLLM%2DVTuber%20%E6%98%AF%E4%B8%80%E6%AC%BE%E5%8A%9F%E8%83%BD%E5%BC%BA%E5%A4%A7%E7%9A%84%E8%AF%AD%E9%9F%B3%E4%BA%A4%E4%BA%92AI%20%E4%BC%B4%E4%BE%A3%EF%BC%8C%E5%AE%83%E4%B8%8D%E4%BB%85%E6%94%AF%E6%8C%81%E5%AE%9E%E6%97%B6%E8%AF%AD%E9%9F%B3%E5%AF%B9%E8%AF%9D%E3%80%81%E8%A7%86%E8%A7%89%E6%84%9F%E7%9F%A5%E5%92%8C%E5%A4%9A%E5%B7%A5%E5%85%B7%E8%B0%83%E7%94%A8%EF%BC%8C%E8%BF%98%E9%85%8D%E5%A4%87%E4%BA%86%E7%94%9F%E5%8A%A8%E7%9A%84Live2D%20%E5%BD%A2%E8%B1%A1%28%E6%94%AF%E6%8C%81Cubism,%E4%BB%A5%E5%A4%96%E5%B9%B3%E5%8F%B0%E7%A6%BB%E7%BA%BF%E8%BF%90%E8%A1%8C%E7%9A%84%E5%BC%80%E6%BA%90%E6%96%B9%E6%A1%88%EF%BC%8C%E5%A4%8D%E7%8E%B0%E9%97%AD%E6%BA%90%E7%9A%84AI%20Vtuber%20neuro%2Dsama%20%E3%80%82%20%E6%9C%AC%E9%A1%B9%E7%9B%AE%E6%AD%A3%E5%A4%84%E4%BA%8E%E7%A7%AF%E6%9E%81%E5%BC%80%E5%8F%91%E9%98%B6%E6%AE%B5%EF%BC%8C%E6%9C%AA%E6%9D%A5%E8%BF%98%E6%9C%89%E8%AE%B8%E5%A4%9A%E4%BB%A4%E4%BA%BA%E5%85%B4%E5%A5%8B%E7%9A%84%E5%8A%9F%E8%83%BD%E5%8D%B3%E5%B0%86%E6%8E%A8%E5%87%BA%EF%BC%81%20%F0%9F%9A%80%20%E6%9F%A5%E7%9C%8B%E6%88%91%E4%BB%AC%E7%9A%84Roadmap%EF%BC%8C%E4%BA%86%E8%A7%A3%E6%9B%B4%E6%96%B0%E8%AE%A1%E5%88%92%E3%80%82)
1. **耳朵（語音辨識 ASR）：** `Faster-Whisper` 或 `FunASR`，即時將你的麥克風語音轉成文字（支援隨時插話打斷 AI）。 [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=%F0%9F%8C%8D%20TTS%20translation%20support%20%28e.g.%2C%20chat%20in,cpp%2C%20Whisper%2C%20Groq%20Whisper%2C%20Azure%20ASR%2C%20etc.)
2. **大腦（語言模型 LLM）：** 透過 `Ollama` 或 `vLLM` 在本地運行開源模型（如 `Qwen`、`Gemma`、`Llama` 系列），透過系統提示詞（System Prompt）設定角色性格與長期記憶。 [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=%F0%9F%8C%8D%20TTS%20translation%20support%20%28e.g.%2C%20chat%20in,cpp%2C%20Whisper%2C%20Groq%20Whisper%2C%20Azure%20ASR%2C%20etc.)
3. **嘴巴（語音合成 TTS）：** 將 LLM 產生的回覆丟給本地的 `GPT-SoVITS` 或 `CosyVoice`，即時合成出該角色的聲音。 [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=%F0%9F%8E%99%EF%B8%8F%20Automatic%20Speech%20Recognition%20%28ASR%29%3A%20sherpa%2Donnx%2C%20FunASR%2C,file%20modifications%2C%20without%20delving%20into%20the%20code.)
4. **身體（形象與動作驅動）：** 串接 **Live2D**（支援 Cubism 5）或 3D **VRM** 模型，根據語音波形同步對嘴，並解析 LLM 輸出的情緒標籤（如 `[開心]`、`[生氣]`）觸發對應的表情與肢體動作。 [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=*%20%F0%9F%8E%AF%20Advanced%20interaction%20features%3A%20%F0%9F%91%81%EF%B8%8F%20Visual,to%20control%20model%20expressions%20from%20the%20backend.)

---

### 二、 商業付費軟體 vs. 本地開源方案比較

| 比較維度 | 雲端付費商業軟體 | 本地開源方案（自建開發） |
| :--- | :--- | :--- |
| **內容審查限制** | **極嚴格**（禁止名人、政治人物、版權角色、成人內容） | **完全無限制**（可自由惡搞、二創、高度客製化） |
| **生成品質上限** | 頂尖（尤其在複雜物理動作與 4K 長鏡頭） | 準商業水準（語音與換臉幾乎無感，影片生成略遜一籌） |
| **硬體門檻** | 無（瀏覽器打開就能用，靠雲端算力） | **高**（強烈依賴 NVIDIA 獨立顯示卡與 VRAM 容量） |
| **即時互動延遲** | 受限於網路傳輸與排隊機制 | 本地 GPU 推論延遲極低，可做到流暢語音對話 |
| **使用成本** | 按月訂閱或按點數計費，大量測試成本高 | 一次性硬體投資，後續生成與開發 **完全免費** |

---

### 三、 自行開發的硬體門檻與入門路線

如果你想自己動手研究並搭建這套系統，**硬體核心在於 NVIDIA 顯示卡的 VRAM（顯示記憶體）容量**（因為絕大多數開源 AI 專案都基於 NVIDIA CUDA 生態開發）： [LTX](https://ltx.io/blog/open-source-lip-sync-models#:~:text=The%20authors%20offer%20a%20separate%20HD%20commercial,according%20to%20its%20Hugging%20Face%20model%20card.)

* **入門級（8GB – 12GB VRAM，例如 RTX 3060 12G / 4060 Ti 16G / 4070）：**
  已經足以流暢運行 **GPT-SoVITS（聲音克隆）**、**RVC（AI 翻唱）**、**FaceFusion（換臉）**、**LivePortrait（表情驅動）**，以及完整的 **Open-LLM-VTuber 虛擬夥伴**（搭配量化版的 7B～9B 參數大語言模型）。 [Mago](https://www.mago.studio/open-source-ai-video-generator#:~:text=Strengths.%20Hardware.%20License%20notes.%20Wan%202.2.%20Solid,audio.%20Runs%20on%208%20GB%20with%20offloading.) [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=%F0%9F%94%8A%20Text%2Dto%2DSpeech%20%28TTS%29%3A%20sherpa%2Donnx%2C%20pyttsx3%2C%20MeloTTS%2C%20Coqui%2DTTS%2C,AI%20companion's%20persona%20by%20modifying%20the%20Prompt.)
* **進階級（16GB – 24GB VRAM，例如 RTX 3090 / 4090 / 5090）：**
  可以順暢運行本地影片生成大模型（如 **Wan 2.2**、**LTX-2.5**）來做自創劇情影片，或在運行即時虛擬夥伴時，同時載入更大參數的語言模型與高精度語音模型而不爆顯存。 [LTX](https://ltx.io/blog/open-source-lip-sync-models#:~:text=The%20prompt%20template%20is%20%5BSpeaker%5D%20is%20speaking,speech%20from%20dialogue%20quoted%20in%20the%20prompt.)

#### 建議的循序漸進學習路徑：
1. **第一步（玩聲音）：** 先在電腦安裝 **GPT-SoVITS** 或 **RVC**，找一段 10 秒鐘的角色乾淨語音，體驗在本地訓練並生成專屬音色。 [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=%F0%9F%94%8A%20Text%2Dto%2DSpeech%20%28TTS%29%3A%20sherpa%2Donnx%2C%20pyttsx3%2C%20MeloTTS%2C%20Coqui%2DTTS%2C,AI%20companion's%20persona%20by%20modifying%20the%20Prompt.)
2. **第二步（玩視覺）：** 安裝 **ComfyUI**（開源 AI 視覺工作流標準介面），透過社群現成的節點工作流體驗 **FaceFusion 換臉** 與 **LivePortrait / LatentSync 對嘴**。 [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=*%20%F0%9F%8E%AF%20Advanced%20interaction%20features%3A%20%F0%9F%91%81%EF%B8%8F%20Visual,to%20control%20model%20expressions%20from%20the%20backend.) [Mago](https://www.mago.studio/open-source-ai-video-generator#:~:text=Mago%20is%20an%20open%20source%20AI%20video,locally%20and%20change%20it%20however%20you%20want.)
3. **第三步（串接互動夥伴）：** 安裝 **Ollama** 跑起本地語言模型，再部署 **Open-LLM-VTuber**，把你的聲音模型與免費的 Live2D 角色皮套串接起來，就能在桌面上養出一個完全屬於你的離線 AI 夥伴。 [GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=About.%20Talk%20to%20any%20LLM%20with%20hands%2Dfree,Live2D%20avatar%20running%20locally%20across%20platforms.%20open%2Dllm%2Dvtuber.github.io%2F)

## Sources
- [Open Source AI Video Generator: What You Can Run in 2026 - Mago](https://www.mago.studio/open-source-ai-video-generator#:~:text=What%20is%20an%20open%20source%20AI%20video,interface%3A%20the%20thing%20you%20actually%20work%20in.) (mago)
- [Open-LLM-VTuber - GitHub](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber?ref=completeaitraining.com#:~:text=%F0%9F%8C%8D%20TTS%20translation%20support%20%28e.g.%2C%20chat%20in,cpp%2C%20Whisper%2C%20Groq%20Whisper%2C%20Azure%20ASR%2C%20etc.) (github)
- [Best Open-Source Lip Sync & Talking Head Models In 2026 \| LTX Blog](https://ltx.io/blog/open-source-lip-sync-models#:~:text=MuseTalk%20has%20the%20most%20permissive%20license%20here%3A,from%20single%2Dframe%20generation.%20*%20%234%20LatentSync%201.6.) (ltx)
- [10 Best Open-Source Lip Sync & Talking Head Models (2026)](https://sadtalker.ai/open-source-lip-sync-models#:~:text=Input%3A%20Square%20photo%20%2B%20WAV%20audio.%20Watch,frames.%20GitHub%20repo%3A%20antgroup%2Fechomimic_v3.%20*%207.%20V%2DExpress.) (sadtalker)
- [Best Free Open-Source AI Lip-Sync Tools 2026 — Compared, Ranked](https://www.pixazo.ai/blog/best-open-source-ai-lip-sync-models#:~:text=Hallo3%20uses%20a%20temporal%2Dconsistency%20module%20that%20keeps,high%20resolution.%20*%20Handles%20head%20movement%20gracefully.) (pixazo)
- [项目简介 - Open LLM Vtuber](https://open-llm-vtuber.github.io/docs/intro/#:~:text=%E9%A1%B9%E7%9B%AE%E7%AE%80%E4%BB%8B%20%E5%B8%B8%E8%A7%81%E9%97%AE%E9%A2%98%E6%96%87%E6%A1%A3%20%E6%9C%AC%E9%A1%B9%E7%9B%AE%E4%BB%8D%E5%A4%84%E4%BA%8E%E6%97%A9%E6%9C%9F%E9%98%B6%E6%AE%B5%EF%BC%8C%E7%9B%AE%E5%89%8D%E6%AD%A3%E5%9C%A8%E7%A7%AF%E6%9E%81%E5%BC%80%E5%8F%91%E4%B8%AD%E3%80%82%20Open%2DLLM%2DVTuber%20%E6%98%AF%E4%B8%80%E6%AC%BE%E5%8A%9F%E8%83%BD%E5%BC%BA%E5%A4%A7%E7%9A%84%E8%AF%AD%E9%9F%B3%E4%BA%A4%E4%BA%92AI%20%E4%BC%B4%E4%BE%A3%EF%BC%8C%E5%AE%83%E4%B8%8D%E4%BB%85%E6%94%AF%E6%8C%81%E5%AE%9E%E6%97%B6%E8%AF%AD%E9%9F%B3%E5%AF%B9%E8%AF%9D%E3%80%81%E8%A7%86%E8%A7%89%E6%84%9F%E7%9F%A5%E5%92%8C%E5%A4%9A%E5%B7%A5%E5%85%B7%E8%B0%83%E7%94%A8%EF%BC%8C%E8%BF%98%E9%85%8D%E5%A4%87%E4%BA%86%E7%94%9F%E5%8A%A8%E7%9A%84Live2D%20%E5%BD%A2%E8%B1%A1%28%E6%94%AF%E6%8C%81Cubism,%E4%BB%A5%E5%A4%96%E5%B9%B3%E5%8F%B0%E7%A6%BB%E7%BA%BF%E8%BF%90%E8%A1%8C%E7%9A%84%E5%BC%80%E6%BA%90%E6%96%B9%E6%A1%88%EF%BC%8C%E5%A4%8D%E7%8E%B0%E9%97%AD%E6%BA%90%E7%9A%84AI%20Vtuber%20neuro%2Dsama%20%E3%80%82%20%E6%9C%AC%E9%A1%B9%E7%9B%AE%E6%AD%A3%E5%A4%84%E4%BA%8E%E7%A7%AF%E6%9E%81%E5%BC%80%E5%8F%91%E9%98%B6%E6%AE%B5%EF%BC%8C%E6%9C%AA%E6%9D%A5%E8%BF%98%E6%9C%89%E8%AE%B8%E5%A4%9A%E4%BB%A4%E4%BA%BA%E5%85%B4%E5%A5%8B%E7%9A%84%E5%8A%9F%E8%83%BD%E5%8D%B3%E5%B0%86%E6%8E%A8%E5%87%BA%EF%BC%81%20%F0%9F%9A%80%20%E6%9F%A5%E7%9C%8B%E6%88%91%E4%BB%AC%E7%9A%84Roadmap%EF%BC%8C%E4%BA%86%E8%A7%A3%E6%9B%B4%E6%96%B0%E8%AE%A1%E5%88%92%E3%80%82) (github)

## User:

> 12/10/2026 16:50:34

好的 以下都是針對開源模型 針對影片來說 由於我的偏好還是動畫為主 因此如果要弄相關影片 我比較會是 使用可能某動畫的片段 2d或3d 然後我可能會希望特定景物可以替換 或是某個角色替換為我的角色 然後可能變成我的那角色來做原角色的動作台詞 然後聲音也換 這一類相關的模型技術有哪一些 可以說明他們是如何辦到的嗎 以及通常要如何使用 我上面指的是會整個替換角色的 那如果說只是單獨換臉然後聲音 其他身體不變 或換頭等等 這樣又可以如何辦到 我要你詳細說明

## Gemini:

> 12/10/2026 16:50:34 · 4 Hydrogen High

> **Thinking steps**
>
> **Evaluated open-source animation models**
>
> Identified leading open-source frameworks like AnimateDiff and Stable Video Diffusion alongside specialized 2D and 3D animation pipelines to match open-source local video generation requirements.
>
> **Analyzed animation editing frameworks**
>
> Identified Wan VACE, MimicMotion, and SAM 2 tracking combined with LivePortrait as open-source solutions for full character and head swapping in 2D and 3D animation.
>
> **Reviewed character animation capabilities**
>
> Examined the Wan2.2-Animate unified framework developed by Alibaba Tongyi Lab, focusing on its dual functionality for character animation generation and facial expression extraction during replacement tasks.
>
> **Synthesized open-source techniques**
>
> Synthesized cutting-edge open-source technical methodologies from retrieved search data, organizing the 2025 and 2026 advancements into an authoritative architectural overview.
>
> **Structured 2d and 3d animation replacement pipelines**
>
> Categorized open source technical workflows for anime and 3d animation clips into character replacement and face swap scenarios using segmentation tracking and video diffusion models.
>
> **Detailed open source video replacement and voice synchronization pipelines**
>
> Mapped technical workflows for Wan 2.2 VACE, MoCha, and MiniMax H3 architectures utilizing SAM 2 and SAM 3 segmentation tracking, dual-stream conditional injection, and Relighting LoRA models for frame-by-frame character and scene substitution.
>
> **Compared facial swapping and head replacement workflows**
>
> Differentiated between face swap and complete head replacement for 2d animation, explaining why traditional realistic tools fail on cel-shaded art and evaluating sam 2 masking with local video diffusion models alongside liveportrait implicit keypoint warping.

針對 **2D 與 3D 動畫影片**進行角色替換、景物修改或局部換臉／換頭，技術邏輯與真人影片有顯著差異。真人換臉依賴寫實五官偵測（如 InsightFace），在 2D 賽璐珞大眼、誇張比例與非寫實髮型輪廓上幾乎會失效；因此目前開源社群在動畫領域的主流做法，是採用**「影片逐幀遮罩分割（SAM）＋ 條件式影片擴散重繪（Wan-Animate / VACE / MoCha）」**，再搭配**「語音轉換與唇形同步（RVC / LatentSync）」**的模組化管線。 [GitHub](https://github.com/wan-animate/wananimate#:~:text=Animate%20photos%20and%20replace%20characters%20in%20videos,video%20movements%20and%20expressions.%20*%20Character%20Replacement.)

以下針對你提到的兩種核心需求，詳細拆解背後的開源模型技術、運作原理與實際操作流程：

---

### 一、 整隻角色替換 ＋ 特定景物替換 ＋ 動作台詞與聲音還原

當你想把動畫中的某個角色整隻換成你的自訂角色（讓新角色完整重現原角色的動作、走位與台詞），或是替換畫面中的特定建築、道具與背景物件時，主要依賴以下開源技術組合： [GitHub](https://github.com/D3voz/openjutsu#:~:text=Openjutsu.%20An%20open%2Dsource%2C%20Genjutsu%2Dstyle%20character%20and%20object,8B%20to%20describe%20the%20pictures%20and%20shots.)

#### 1. 核心開源模型技術
* **Wan 2.2-Animate（角色動作遷移與全替換專用）：** 阿里通義實驗室開源的統一架構（14B 參數，支援 FP8 量化與 `lightx2v` 蒸餾加速，約 6 步即可出圖）。 [GitHub](https://github.com/wan-animate/wananimate#:~:text=Developed%20by%20Alibaba%20Tongyi%20Lab%2C%20it%20brings,weights%20and%20source%20code%20available%20on%20GitHub.) 它內建專門的 **Replacement Mode（替換模式）**，能從原動畫提取角色肢體動作與細微表情，將原角色抹除並替換為你的角色設定圖，同時透過專屬的 **Relighting LoRA** 自動模擬原動畫的環境光影與賽璐珞色調，對 2D 與 3D 動畫風格都有極高的適應力。 [GitHub](https://github.com/wan-animate/wananimate#:~:text=Developed%20by%20Alibaba%20Tongyi%20Lab%2C%20it%20brings,weights%20and%20source%20code%20available%20on%20GitHub.)
* **Wan 2.1 / 2.2 VACE（All-in-One 影片局部重繪與景物替換）：** 專為影片編輯設計的統一模型，將「遮罩重繪（Inpainting）」與「參考圖引導（Reference-to-Video）」整合在單一架構中。 [YouTube](https://www.youtube.com/watch?v=L9OJ-RsDNlY) 除了換整隻角色，它更是**「替換特定景物、武器道具或背景元素」**的主力工具——只要把想換掉的景物遮罩起來並給一張新物件參考圖，模型就會順著原本的運鏡透視把它替換掉。
* **MoCha（無骨架端到端角色替換）：** 針對誇張 2D 動畫或非人形角色，傳統骨架偵測（OpenPose）經常抓不準關節。MoCha 不依賴骨架提取，只需在影片第一幀標記目標遮罩並提供新角色參考圖，即可直接跨幀理解空間運動並完成角色替換。
* **Openjutsu / MiniMax H3 開源工作流：** 結合 SAM 3.1 追蹤與影片擴散模型的一站式換角管線，能在保留原片鏡頭剪輯節奏與背景動態的前提下替換指定角色。 [GitHub](https://github.com/D3voz/openjutsu#:~:text=Openjutsu.%20An%20open%2Dsource%2C%20Genjutsu%2Dstyle%20character%20and%20object,8B%20to%20describe%20the%20pictures%20and%20shots.)

#### 2. 它們是如何辦到的？（底層運作原理）
1. **時空輪廓追蹤與挖空（SAM 2 / SAM 3）：** 系統先在影片第一幀點選要替換的角色或景物，利用 Segment Anything 模型的時序記憶機制，自動追蹤該目標在整段影片每一幀的精準邊界並生成動態遮罩（Mask）。 [GitHub](https://github.com/D3voz/openjutsu#:~:text=Openjutsu.%20An%20open%2Dsource%2C%20Genjutsu%2Dstyle%20character%20and%20object,8B%20to%20describe%20the%20pictures%20and%20shots.) 接著將遮罩區域像素挖空，防止原角色的衣服輪廓或髮型殘影干擾新角色生成。 [GitHub](https://github.com/D3voz/openjutsu#:~:text=Openjutsu.%20An%20open%2Dsource%2C%20Genjutsu%2Dstyle%20character%20and%20object,8B%20to%20describe%20the%20pictures%20and%20shots.)
2. **雙流條件控制（動作流 ＋ 外觀流）：**
   * **動作控制流：** 從原動畫提取 2D/3D 關鍵點骨架、深度圖（Depth）或光流（Optical Flow），作為「動作指揮棒」，強制新角色在每一幀都做出一模一樣的揮手、轉身與重心轉移。
   * **外觀鎖定流：** 透過 CLIP Vision 與 VAE 將你準備的角色立繪（建議提供正面＋側面設定圖）編碼為特徵向量，透過 Cross-Attention 注入擴散模型的每一層，確保角色的髮色、服裝細節在動作劇烈時不會變形。
3. **邊緣重打光（Environmental Relighting）：** 模型會讀取遮罩邊緣周圍的背景色溫與明暗方向（例如夕陽逆光或室內暗調），透過 Relighting LoRA 重新計算新角色邊緣的受光面，消除生硬的「貼圖感」。

#### 3. 聲音與台詞對嘴如何同步完成？
動畫配音有「保留原聲優演技節奏」與「改寫全新台詞」兩種做法：
* **做法 A（保留原台詞與語氣 → 語音轉換 SVC）：**
  1. 用 **UVR5** 或 **Demucs** 將動畫片段分離成「純人聲（Vocals）」與「BGM／音效」。
  2. 用 **RVC**（或 Seed-VC）將純人聲轉換成你目標角色的音色。這樣能 **100% 保留原配音員的語速、喘息、激動情緒與停頓時間點**。
  3. 由於節奏完全一致，若重繪時已跟隨原角色嘴型動作，通常已相當吻合；若有細微偏差，再用 **LatentSync 1.6** 對嘴部做一次局部重繪微調，最後與 BGM 混音即可。
* **做法 B（改寫台詞內容 → 語音克隆 TTS）：**
  1. 用 **GPT-SoVITS** 或 **CosyVoice** 克隆角色音色，輸入新台詞生成語音。
  2. 將換好角色的影片與新語音送入 **LatentSync 1.6** 或 **EchoMimicV3**，根據新音訊的音素重新生成對應的嘴型開合與下巴微動。

#### 4. 實際如何使用？（標準 ComfyUI 實作流程）
目前這類任務幾乎都在 **ComfyUI** 中以節點工作流串接執行，16GB–24GB VRAM 的顯示卡搭配 FP8 量化模型即可順暢運行： [GitHub](https://github.com/D3voz/openjutsu#:~:text=Or%20change%20their%20hair%20or%20clothes%2C%20remove,Advanced%3A%20several%20people%2C%20pick%20who%20becomes%20who.)
1. **素材準備：** 截取 3～8 秒的動畫片段（建議先拆成單一鏡頭，避免跨鏡剪輯造成追蹤斷裂），並準備一張乾淨背景（白底或灰底）的新角色全身／半身圖。
2. **遮罩生成：** 在 ComfyUI 載入影片，使用 `SAM2 Video Segmentation` 節點在第一幀點選原角色（或想替換的特定景物），自動輸出整段影片的遮罩序列。 [YouTube](https://www.youtube.com/watch?v=L9OJ-RsDNlY)
3. **影像重繪：** 載入 `Wan2.2-Animate`（或 `Wan-VACE`）工作流，輸入原影片、遮罩序列與新角色參考圖，設定提示詞描述動作與畫風（如 `2D anime style, cel shading`），執行生成。 [GitHub](https://github.com/wan-animate/wananimate#:~:text=Developed%20by%20Alibaba%20Tongyi%20Lab%2C%20it%20brings,weights%20and%20source%20code%20available%20on%20GitHub.)
4. **畫質修復與音軌合成：** 動畫重繪後線條有時會略微變軟，可接一層 `Real-ESRGAN (Anime6B)` 或 `SeedVR2` 進行動畫專用超解析度銳化，最後透過 `VHS_VideoCombine` 節點將 RVC 轉換後的音軌與原 BGM 合併輸出。 [Comfy](https://comfy.org/hub/workflows/video-face-swap-bed989744195/#:~:text=process%20every%20frame%20for%20best%20temporal%20consistency.,the%20face%20is%20misaligned%20or%20too%20big%2Fsmall%3F)

---

### 二、 只單獨換臉或只換整顆頭（身體、服裝、背景完全不變） [GitHub](https://github.com/D3voz/openjutsu)

如果你希望原角色的身體動作、制服／盔甲、手部互動與背景環境 **100% 保持原片像素不變**，只替換頭部與聲音，實作上必須先區分「只換臉」與「換整顆頭」： [GitHub](https://github.com/wan-animate/wananimate#:~:text=Developed%20by%20Alibaba%20Tongyi%20Lab%2C%20it%20brings,weights%20and%20source%20code%20available%20on%20GitHub.)

#### 1. 動畫二創的關鍵：「換臉」vs.「換頭」
* **只換臉（Face Swap）：** 保留原角色的髮型、髮色、耳朵與頭型輪廓，只替換眼睛、鼻子、嘴巴與臉部神情（適合兩人髮型接近，或純粹把某角色的表情臉 P 到另一人身上做惡搞迷因）。 [Comfy](https://comfy.org/hub/workflows/wan2-2-animate-automatic-character-replacement-f49b24114ea9/#:~:text=Wan2.2%20Animate%2C%20Character%20Animation%20and%20Replacement.%20*,SCAIL%2D2%3A%20Character%20Replacement.%20*%20Video%20Face%20Swap.)
* **換整顆頭（Head Swap）：** 動畫角色的辨識度 **70% 取決於髮型輪廓、呆毛、獸耳或頭飾**。 [YouTube](https://www.youtube.com/watch?v=3dH0-yyBK-I) 如果只換五官而留著原角色的雙馬尾，看起來會非常違和，因此動畫角色替換更常採用「連同頭髮一起換掉」的換頭方案。

#### 2. 開源模型如何辦到局部換臉／換頭？
在本地端主要有三種成熟方案，依轉頭幅度與精細度選擇：

* **方案一：SAM 2 頭部局部遮罩 ＋ Wan VACE 局部重繪（精細度最高，支援大角度轉頭）** [YouTube](https://www.youtube.com/watch?v=L9OJ-RsDNlY)
  * **運作原理：** 與整隻替換相同，但 SAM 2 只框選原角色的「臉部五官區（換臉）」或「整顆頭含頭髮（換頭）」，並對遮罩邊緣做羽化（Mask Feathering，特別是脖子與衣領交界處）。透過 `Inpaint Crop & Stitch` 節點，系統會自動把每一幀的頭部區域裁切並放大到高解析度送入 **Wan 2.1/2.2 VACE**（或結合你的角色 **Illustrious-XL / Flux LoRA**）重繪，完成後再精準貼回原畫面的身體座標上。 [YouTube](https://www.youtube.com/watch?v=L9OJ-RsDNlY)
  * **優勢：** 身體、衣服皺褶與背景完全不會被模型重新計算，零畫質損失，且能處理側臉、低頭等大角度動作。 [Comfy](https://comfy.org/hub/workflows/wan-animate-2-2-character-replacement-workflow-840b6e4c3983/#:~:text=%E8%89%B2%E8%B0%83%E8%89%B3%E4%B8%BD%EF%BC%8C%E8%BF%87%E6%9B%9D%EF%BC%8C%E9%9D%99%E6%80%81%EF%BC%8C%E7%BB%86%E8%8A%82%E6%A8%A1%E7%B3%8A%E4%B8%8D%E6%B8%85%EF%BC%8C%E5%AD%97%E5%B9%95%EF%BC%8C%E9%A3%8E%E6%A0%BC%EF%BC%8C%E4%BD%9C%E5%93%81%EF%BC%8C%E7%94%BB%E4%BD%9C%EF%BC%8C%E7%94%BB%E9%9D%A2%EF%BC%8C%E9%9D%99%E6%AD%A2%EF%BC%8C%E6%95%B4%E4%BD%93%E5%8F%91%E7%81%B0%EF%BC%8C%E6%9C%80%E5%B7%AE%E8%B4%A8%E9%87%8F%EF%BC%8C%E4%BD%8E%E8%B4%A8%E9%87%8F%EF%BC%8CJPEG%E5%8E%8B%E7%BC%A9%E6%AE%8B%E7%95%99%EF%BC%8C%E4%B8%91%E9%99%8B%E7%9A%84%EF%BC%8C%E6%AE%8B%E7%BC%BA%E7%9A%84%EF%BC%8C%E5%A4%9A%E4%BD%99%E7%9A%84%E6%89%8B%E6%8C%87%EF%BC%8C%E7%94%BB%E5%BE%97%E4%B8%8D%E5%A5%BD%E7%9A%84%E6%89%8B%E9%83%A8%EF%BC%8C%E7%94%BB%E5%BE%97%E4%B8%8D%E5%A5%BD%E7%9A%84%E8%84%B8%E9%83%A8%EF%BC%8C%E7%95%B8%E5%BD%A2%E7%9A%84%EF%BC%8C%E6%AF%81%E5%AE%B9%E7%9A%84%EF%BC%8C%E5%BD%A2%E6%80%81%E7%95%B8%E5%BD%A2%E7%9A%84%E8%82%A2%E4%BD%93%EF%BC%8C%E6%89%8B%E6%8C%87%E8%9E%8D%E5%90%88%EF%BC%8C%E9%9D%99%E6%AD%A2%E4%B8%8D%E5%8A%A8%E7%9A%84%E7%94%BB%E9%9D%A2%EF%BC%8C%E6%9D%82%E4%B9%B1%E7%9A%84%E8%83%8C%E6%99%AF%EF%BC%8C%E4%B8%89%E6%9D%A1%E8%85%BF%EF%BC%8C%E8%83%8C%E6%99%AF%E4%BA%BA%E5%BE%88%E5%A4%9A%EF%BC%8C%E5%80%92%E7%9D%80%E8%B5%B0%20*%20Seed.%20Leave%20empty%20for%20a,a%20number%20to%20repeat%20one.%20*%20Steps.)

* **方案二：LivePortrait 動畫模式（速度極快，五官特徵 100% 鎖定）**
  * **運作原理：** `LivePortrait` 原生支援二次元動漫模式（Anime Mode），它走的是**「幾何變形場（Motion Warping）」**而非從頭重畫像素。模型會讀取原動畫角色的臉部微表情（眨眼、挑眉、張嘴、歪頭的隱式關鍵點），直接將你提供的角色大頭照進行網格變形驅動，再透過局部貼回節點融合到原身體上。
  * **優勢：** 推論速度極快（數秒內完成），且角色的眼睛畫風、瞳色絕對不會像擴散模型那樣偶爾產生微幅閃爍；缺點是若原角色有「從正面轉到全背面」的大幅度頭部旋轉，靜態大頭照無法憑空生成後腦勺。

* **方案三：LTX-2.3 / 專用局部換臉 LoRA 工作流** [Comfy](https://comfy.org/hub/workflows/video-face-swap-bed989744195/#:~:text=For%20quality%20checks%2C%20ImageConcanate%20can%20assemble%20side%2Dby%2Dside,LTX%202.3%20LoRA%20by%20%40Alissonerdx%20into%20ComfyUI%2Fmodels%2Floras.)
  * **運作原理：** 利用 `ReservedRegionFrameComposer`（保留區域幀合成器）鎖定頭部邊界框，搭配專門訓練的局部特徵替換 LoRA 進行影片擴散推論，在保持極高幀間穩定性的同時替換臉部特徵。 [Comfy](https://comfy.org/hub/workflows/video-face-swap-bed989744195/#:~:text=The%20custom%20face%2Dswap%20node%20%28dc72113f%2D8276%2D4a5a%2Daf12%2D85d6bec89ed5%29%20applies%20the,the%20driving%20video.%20Avoid%20aggressive%20frame%20skipping%3B)

---

### 三、 補充：針對「3D 動畫」的另一條高精準路線

如果你的素材本身是 **3D 動畫**，或者你手邊已經有自己角色的 3D 模型（`.vrm` / `.fbx`），除了上述「影片像素級重繪」之外，還有一條開源工業級路線：
* **3D 動作捕捉反推（Video Mocap）＋ Blender 重定向：** 使用開源的 **GVHMR** 或 **WHAM** 模型，直接從原 2D/3D 動畫影片中反推出人物在三維空間中的骨架旋轉數據（SMPL-X 格式），再匯入 **Blender** 透過骨骼重定向（Retargeting）套用到你的 3D 角色模型上直接渲染。這條路線完全不會有 AI 影片常見的「手指變形」或「幀間閃爍」，且能自由調整攝影機視角與打光。

---

### 四、 應用場景與開源工具選型對照

| 目標需求 | 推薦開源核心模型 | 關鍵輔助工具 | 優勢與適用情境 |
| :--- | :--- | :--- | :--- |
| **整隻角色替換**（保留動作） | **Wan 2.2-Animate** / **MoCha** | SAM 2、Relighting LoRA | 動作與光影融合度最佳，適合完整演出片段 |
| **特定景物／道具替換** | **Wan 2.1 / 2.2 VACE** | SAM 2 / SAM 3 遮罩追蹤 | 精準抽換場景物件，其餘畫面保持不變 |
| **只換整顆頭**（含髮型輪廓） | **Wan VACE** ＋ 角色 LoRA | Inpaint Crop & Stitch | 身體與背景像素級保留，解決動畫髮型辨識度問題 |
| **只換五官表情**（正側臉） | **LivePortrait (Anime)** | Face Parsing 遮罩 | 速度最快、五官零走樣，適合臉部特寫迷因 |
| **聲音替換與精準對嘴** | **RVC** ＋ **LatentSync 1.6** | UVR5（人聲分離） | 完整保留原聲優語氣節奏，唇形同步自然 |

## Sources
- [wan-animate/wananimate - GitHub](https://github.com/wan-animate/wananimate#:~:text=Animate%20photos%20and%20replace%20characters%20in%20videos,video%20movements%20and%20expressions.%20*%20Character%20Replacement.) (github)
- [GitHub - D3voz/openjutsu: One-click character swap for videos: an](https://github.com/D3voz/openjutsu#:~:text=Openjutsu.%20An%20open%2Dsource%2C%20Genjutsu%2Dstyle%20character%20and%20object,8B%20to%20describe%20the%20pictures%20and%20shots.) (github)
- [Easily Swap Subjects with VACE\! VACE Replace Video AI Tutorial](https://www.youtube.com/watch?v=L9OJ-RsDNlY) (youtube)
- [Video Face Swap Workflow - Comfy](https://comfy.org/hub/workflows/video-face-swap-bed989744195/#:~:text=process%20every%20frame%20for%20best%20temporal%20consistency.,the%20face%20is%20misaligned%20or%20too%20big%2Fsmall%3F) (comfy)
- [Wan2.2 Animate: Automatic Character Replacement - Comfy](https://comfy.org/hub/workflows/wan2-2-animate-automatic-character-replacement-f49b24114ea9/#:~:text=Wan2.2%20Animate%2C%20Character%20Animation%20and%20Replacement.%20*,SCAIL%2D2%3A%20Character%20Replacement.%20*%20Video%20Face%20Swap.) (comfy)
- [VACE, the Top FREE FACESWAP Tool\! No InSwapper ... - YouTube](https://www.youtube.com/watch?v=3dH0-yyBK-I) (youtube)
- [Wan Animate 2.2 Character Replacement Workflow - Comfy](https://comfy.org/hub/workflows/wan-animate-2-2-character-replacement-workflow-840b6e4c3983/#:~:text=%E8%89%B2%E8%B0%83%E8%89%B3%E4%B8%BD%EF%BC%8C%E8%BF%87%E6%9B%9D%EF%BC%8C%E9%9D%99%E6%80%81%EF%BC%8C%E7%BB%86%E8%8A%82%E6%A8%A1%E7%B3%8A%E4%B8%8D%E6%B8%85%EF%BC%8C%E5%AD%97%E5%B9%95%EF%BC%8C%E9%A3%8E%E6%A0%BC%EF%BC%8C%E4%BD%9C%E5%93%81%EF%BC%8C%E7%94%BB%E4%BD%9C%EF%BC%8C%E7%94%BB%E9%9D%A2%EF%BC%8C%E9%9D%99%E6%AD%A2%EF%BC%8C%E6%95%B4%E4%BD%93%E5%8F%91%E7%81%B0%EF%BC%8C%E6%9C%80%E5%B7%AE%E8%B4%A8%E9%87%8F%EF%BC%8C%E4%BD%8E%E8%B4%A8%E9%87%8F%EF%BC%8CJPEG%E5%8E%8B%E7%BC%A9%E6%AE%8B%E7%95%99%EF%BC%8C%E4%B8%91%E9%99%8B%E7%9A%84%EF%BC%8C%E6%AE%8B%E7%BC%BA%E7%9A%84%EF%BC%8C%E5%A4%9A%E4%BD%99%E7%9A%84%E6%89%8B%E6%8C%87%EF%BC%8C%E7%94%BB%E5%BE%97%E4%B8%8D%E5%A5%BD%E7%9A%84%E6%89%8B%E9%83%A8%EF%BC%8C%E7%94%BB%E5%BE%97%E4%B8%8D%E5%A5%BD%E7%9A%84%E8%84%B8%E9%83%A8%EF%BC%8C%E7%95%B8%E5%BD%A2%E7%9A%84%EF%BC%8C%E6%AF%81%E5%AE%B9%E7%9A%84%EF%BC%8C%E5%BD%A2%E6%80%81%E7%95%B8%E5%BD%A2%E7%9A%84%E8%82%A2%E4%BD%93%EF%BC%8C%E6%89%8B%E6%8C%87%E8%9E%8D%E5%90%88%EF%BC%8C%E9%9D%99%E6%AD%A2%E4%B8%8D%E5%8A%A8%E7%9A%84%E7%94%BB%E9%9D%A2%EF%BC%8C%E6%9D%82%E4%B9%B1%E7%9A%84%E8%83%8C%E6%99%AF%EF%BC%8C%E4%B8%89%E6%9D%A1%E8%85%BF%EF%BC%8C%E8%83%8C%E6%99%AF%E4%BA%BA%E5%BE%88%E5%A4%9A%EF%BC%8C%E5%80%92%E7%9D%80%E8%B5%B0%20*%20Seed.%20Leave%20empty%20for%20a,a%20number%20to%20repeat%20one.%20*%20Steps.) (comfy)

## User:

> 12/10/2026 16:55:40

好的 如果單純以生成影像來看 目前感覺minimax h3是最強的 你基本上也知道他是我的主力而且目前也即將開放相關自己使用的app 那我想了解的是 是不是minimax h3就可以搭配很多相關工具模組模型等 弄好完善的工作流 然後就可以做到以上所提的這一些任務

## Gemini:

> 12/10/2026 16:55:40 · 4 Hydrogen High

> **Thinking steps**
>
> **Compared video generation options**
>
> Evaluated advanced video generation capabilities to determine that MiniMax H3 delivers the strongest performance currently available in the generative artificial intelligence landscape.
>
> **Reviewed multimodal video features**
>
> Analyzed the native integration capabilities of open weights video generation models within node-based visual interfaces in 2026, confirming explicit multimodal reference support for advanced workflow generation.
>
> **Evaluated reference video parameters**
>
> Examined the input constraints and multimodal conditioning limits of the reference generation architecture, establishing that up to nine reference images, three videos, and three audio files can be combined simultaneously to guide identity, motion, and audio output.
>
> **Analyzed modular video editing workflows**
>
> Detailed technical pipelines for character replacement, background substitution, and targeted facial editing using multi-reference inputs and mask tracking to preserve motion and visual fidelity.
>
> **Structured multi-stage animation architecture**
>
> Mapped out a comprehensive four-stage production pipeline for character replacement and scene editing, integrating scene splitting algorithms, selective mask feathering, and multi-model super-resolution to preserve original pixel fidelity.

**完全可行，而且以 MiniMax H3（Ref2VA）作為核心生成引擎，搭配前處理遮罩與後處理音畫模組，正是目前本地端最頂級的自動化工作流架構。** [Comfy Org](https://comfy.org/hub/models/local/minimax-h3-ref2va-pruned-int8-convrot/)

MiniMax H3 Ref2VA 最大的優勢在於它原生支援**多模態混合參考輸入**（單次最多可混用 9 張參考圖、3 段參考影片與 3 段參考音訊，上限 12 個檔案），並在單一潛空間內同時理解「原影片的動作與運鏡」、「新角色的外觀身份」、「環境光影遮擋」以及「立體聲音軌」。這讓它不需要像舊世代工作流那樣外掛一堆容易互相衝突的 ControlNet，就能直接承接「角色替換」與「景物抽換」的重任。 [Layer AI](https://layer.ai/models/minimax-h3-max-recast#:~:text=Reframe%20a%20video%20with%20MiniMax%20H3%20Max%2C,reference%20images.%20*%20VOID%20Video%20Inpainting.%20fal.)

不過，要讓你自家 App 穩定應對你提到的所有任務（尤其是**「動畫風格」**與**「只換頭不換身」**），不能只靠單一 H3 節點硬幹，必須在 H3 的前後串接幾個關鍵模組來補齊它的物理限制：

---

### 一、 以 MiniMax H3 為核心的四大任務拆解與工作流設計

#### 1. 整隻角色替換 ＋ 保留原動作、台詞與換聲音（H3 主力戰場） [Fuser](https://fuser.studio/models/minimax-h3-recast#:~:text=Supply%20up%20to%20four%20photos%20and%20they,photos.%20*%20Cuts%20and%20sound%20carried%20over.)
這是 H3 Ref2VA 最擅長的應用。工作流的核心邏輯是把**「動作來源」**與**「外觀／聲音來源」**拆開餵給模型： [Fuser](https://fuser.studio/models/minimax-h3-recast#:~:text=Supply%20up%20to%20four%20photos%20and%20they,photos.%20*%20Cuts%20and%20sound%20carried%20over.)
* **輸入配置：**
  * **參考影片（Video 1）：** 放入原動畫片段，負責鎖定肢體表演、攝影機運鏡、背景動態與時間軸節奏。 [DomoAI](https://www.domoai.app/zh-Hant/blog/minimax-h3-reference-to-video#:~:text=H3%20%E5%AE%98%E6%96%B9%E5%8F%83%E8%80%83%E7%B4%A0%E6%9D%90%E4%B8%8A%E9%99%90%20MiniMax%20%E7%9B%AE%E5%89%8D%E7%9A%84H3%20%E5%84%B2%E5%AD%98%E5%BA%AB%E5%92%8C%E6%A8%A1%E5%9E%8B%E6%AA%94%E6%A1%88%E5%88%97%E5%87%BA%E4%BA%86%E9%80%99%E4%BA%9B%E6%9C%AC%E6%A9%9FRef2VA%20%E9%99%90%E5%88%B6%EF%BC%9A%20*,%E7%A7%92%E3%80%82%20*%20%E6%9C%AC%E6%A9%9FRef2VA%20%E6%B7%B7%E5%90%88%E4%BD%BF%E7%94%A8%E6%99%82%EF%BC%8C%E5%AA%92%E9%AB%94%E6%AA%94%E6%A1%88%E7%B8%BD%E6%95%B8%E6%9C%80%E5%A4%9A12%20%E5%80%8B%E3%80%82%20*%20%E6%9C%AC%E6%A9%9F%E5%B7%A5%E4%BD%9C%E6%B5%81%E7%A8%8B%E4%B8%AD%E7%9A%84%E5%8F%83%E8%80%83%E9%9F%B3%E8%A8%8A%E5%BF%85%E9%A0%88%E6%90%AD%E9%85%8D%E5%9C%96%E7%89%87%E6%88%96%E5%BD%B1%E7%89%87%EF%BC%8C%E4%B8%8D%E8%83%BD%E6%98%AF%E5%94%AF%E4%B8%80%E7%9A%84%E5%AA%92%E9%AB%94%E8%BC%B8%E5%85%A5%E3%80%82) [WeShop AI](https://www.weshop.ai/solutions/models/mini-max-h3-video-to-video-character-swap-guide#:~:text=A%20front%20portrait%20alone%20is%20not%20enough,texture%20drift%2C%20extra%20objects%2C%20or%20new%20cuts.)
  * **參考圖片（Image 1）：** **關鍵技巧是不要只放一張正面大頭照**，而是用前處理腳本自動將你的角色拼成一張**「多視角設定板（正視圖＋背視圖／側視圖＋臉部特寫）」**放在乾淨底色上。 [WeShop AI](https://www.weshop.ai/solutions/models/mini-max-h3-video-to-video-character-swap-guide#:~:text=Trim%20it%20to%20a%20duration%20supported%20by,setup%2C%20open%20MiniMax%20H3%20in%20WeShop%20AI.) 這樣原角色在動畫裡轉身、低頭或快速移動時，H3 才知道新角色的背面髮型與服裝長什麼樣子，不會憑空亂長。 [WeShop AI](https://www.weshop.ai/solutions/models/mini-max-h3-video-to-video-character-swap-guide#:~:text=Trim%20it%20to%20a%20duration%20supported%20by,setup%2C%20open%20MiniMax%20H3%20in%20WeShop%20AI.)
  * **參考音訊（Audio 1）：** 放入目標角色的乾淨參考語音（2～15 秒）。 [DomoAI](https://www.domoai.app/zh-Hant/blog/minimax-h3-reference-to-video#:~:text=H3%20%E5%AE%98%E6%96%B9%E5%8F%83%E8%80%83%E7%B4%A0%E6%9D%90%E4%B8%8A%E9%99%90%20MiniMax%20%E7%9B%AE%E5%89%8D%E7%9A%84H3%20%E5%84%B2%E5%AD%98%E5%BA%AB%E5%92%8C%E6%A8%A1%E5%9E%8B%E6%AA%94%E6%A1%88%E5%88%97%E5%87%BA%E4%BA%86%E9%80%99%E4%BA%9B%E6%9C%AC%E6%A9%9FRef2VA%20%E9%99%90%E5%88%B6%EF%BC%9A%20*,%E7%A7%92%E3%80%82%20*%20%E6%9C%AC%E6%A9%9FRef2VA%20%E6%B7%B7%E5%90%88%E4%BD%BF%E7%94%A8%E6%99%82%EF%BC%8C%E5%AA%92%E9%AB%94%E6%AA%94%E6%A1%88%E7%B8%BD%E6%95%B8%E6%9C%80%E5%A4%9A12%20%E5%80%8B%E3%80%82%20*%20%E6%9C%AC%E6%A9%9F%E5%B7%A5%E4%BD%9C%E6%B5%81%E7%A8%8B%E4%B8%AD%E7%9A%84%E5%8F%83%E8%80%83%E9%9F%B3%E8%A8%8A%E5%BF%85%E9%A0%88%E6%90%AD%E9%85%8D%E5%9C%96%E7%89%87%E6%88%96%E5%BD%B1%E7%89%87%EF%BC%8C%E4%B8%8D%E8%83%BD%E6%98%AF%E5%94%AF%E4%B8%80%E7%9A%84%E5%AA%92%E9%AB%94%E8%BC%B8%E5%85%A5%E3%80%82)
  * **提示詞結構：** 必須明確劃分「變與不變」，例如：*「將 Video 1 中的角色替換為 Image 1 的角色，嚴格保留原片的肢體動作、手部與道具的遮擋關係（Occlusion）、背景與運鏡，不要新增剪輯或額外物體」*。 [WeShop AI](https://www.weshop.ai/solutions/models/mini-max-h3-video-to-video-character-swap-guide#:~:text=A%20front%20portrait%20alone%20is%20not%20enough,texture%20drift%2C%20extra%20objects%2C%20or%20new%20cuts.)
* **聲音與台詞的雙軌保險：**
  * H3 雖然能直接參考音訊生成帶有新音色的對白，但在動畫二創中，原聲優常有極誇張的語氣起伏、喊叫或喘息。如果發現 H3 原生生成的語音在複雜台詞上偶爾出現「吞字」或「情感不夠到位」，可在工作流中加入一條**並聯音軌管線**：用 **UVR5** 分離原動畫的純人聲與 BGM $\rightarrow$ 用 **RVC** 將純人聲 100% 保留節奏轉換成新角色音色 $\rightarrow$ 最後用 **LatentSync 1.6** 對 H3 生成的影片做一次嘴部微調並替換音軌。這樣既能享有 H3 的頂級畫面融合度，又能確保台詞零失誤。

#### 2. 特定景物、道具或背景替換（SAM 2 ＋ H3 條件抽換） [WeShop AI](https://www.weshop.ai/solutions/models/mini-max-h3-video-to-video-character-swap-guide#:~:text=Review%20these%20areas%20before%20publishing%3A%20*%20Facial,new%20cuts.%20Commercial%20Uses%20for%20Character%20Replacement.)
如果你想把動畫裡的某座城堡、某把武器或特定背景元素換掉，直接用文字叫 H3 改，有時候會不小心連帶改變旁邊角色的站位或表情。
* **補強模組：** 在 H3 前面串接 **SAM 2（Segment Anything 2）** 影片追蹤節點。
* **運作方式：** 只要在第一幀點選要替換的景物生成動態遮罩（Mask），把原影片、遮罩提示與新景物的參考圖一起送入 H3 Ref2VA，並在提示詞鎖定「僅將遮罩標記的物件替換為參考圖物體，保持角色與其餘畫面完全一致」，就能精準抽換場景元素，且 H3 會自動幫新景物算好符合動畫光影的透視與陰影。

#### 3. 只單獨換臉或換整顆頭（身體、服裝、背景 100% 像素不變） [WeShop AI](https://www.weshop.ai/solutions/models/mini-max-h3-video-to-video-character-swap-guide#:~:text=Review%20these%20areas%20before%20publishing%3A%20*%20Facial,new%20cuts.%20Commercial%20Uses%20for%20Character%20Replacement.)
這是設計自動化 App 時**最容易踩坑**的地方。
* **為什麼不能直接整張圖丟進 H3？**
  MiniMax H3 是**全畫幅潛空間擴散模型**。即使你在提示詞寫「只換頭、身體衣服絕對不要動」，整張畫面經過 VAE 編碼與擴散採樣後，原角色的制服褶皺、2D 賽璐珞線條粗細、甚至背景細節都會產生輕微的「全圖重繪感（Texture Drift）」，把原本銳利的動畫線條變軟。 [WeShop AI](https://www.weshop.ai/solutions/models/mini-max-h3-video-to-video-character-swap-guide#:~:text=A%20front%20portrait%20alone%20is%20not%20enough,texture%20drift%2C%20extra%20objects%2C%20or%20new%20cuts.)
* **標準解法：Crop-and-Stitch（局部裁切縫合管線）**
  1. **區域鎖定：** 用 **SAM 2**（針對「連同髮型一起換的換頭術」，動畫角色辨識度極度依賴髮型輪廓）或 **Face Parsing**（針對「只換五官表情」）逐幀框出頭部區域，並對脖子與衣領交界處做**遮罩羽化（Mask Feathering）**。
  2. **局部送入 H3：** 透過 **`Inpaint Crop & Stitch`** 節點，只把每一幀的頭部區塊裁切並放大出來，單獨送入 MiniMax H3 進行參考生成。
  3. **無損貼回：** 生成完成後，系統自動將新頭部縮放並貼回原動畫影格的對應座標。這樣原角色的身體動作、衣服與背景 **100% 維持原始無損像素**，完全不會被 AI 動到。

---

### 二、 整合進自動化 App 的完整管線架構

要把上述功能整合成一個可靠、低重抽率的自動化系統，建議將 H3 定位在管線的「中樞神經」，前後搭配標準化的自動化模組：

| 管線階段 | 核心模組 / 工具 | 負責任務與解決痛點 |
| :--- | :--- | :--- |
| **1. 前處理與切鏡層** | **FFmpeg ＋ SceneDetect** | 自動偵測原動畫的剪輯轉場（Cut），強制在轉場處切分片段，避免跨鏡頭導致動作與身分追蹤崩壞。 |
| **2. 空間與音軌拆解層** | **SAM 2 ＋ UVR5** | SAM 2 產出角色／頭部／景物的逐幀追蹤遮罩；UVR5 預先剝離純人聲與背景音效，供後續聲音克隆或對嘴使用。 |
| **3. 參考素材自動化層** | **Image / Audio Pre-packer** | 自動將用戶上傳的角色圖拼裝為「正／背／特寫三視圖」，並裁剪 2～15 秒乾淨參考音訊，對齊 H3 的 12 檔輸入上限。 |
| **4. 核心影像生成層** | **MiniMax H3 Ref2VA** | 執行全角色替換、景物抽換；若為「純換頭／換臉模式」，則包在 `Inpaint Crop & Stitch` 迴圈內局部執行。 |
| **5. 音畫精修與質檢層** | **RVC ＋ LatentSync ＋ SeedVR2 ＋ 自動 QC** | RVC/LatentSync 確保台詞精準對嘴；SeedVR2 修復 2D 動畫線條銳利度；最後跑自動化 QC 檢測音畫同步率與畫面閃爍偽影，異常才觸發局部重抽。 |

這套架構的優點在於**「重型運算集中、前後處理極輕量」**：SAM 2、UVR5、RVC 與 LatentSync 的顯存佔用與推論時間都遠低於影片擴散模型，不會成為效能瓶頸，卻能幫 MiniMax H3 擋掉絕大多數的「轉場崩壞、線條變糊、嘴型對不上、身體被誤改」等問題，大幅降低後續重抽（Retry）的算力成本。

## Sources
- [minimax\_h3\_ref2va\_pruned\_int8](https://comfy.org/hub/models/local/minimax-h3-ref2va-pruned-int8-convrot/) (comfy)
- [MiniMax H3 Max Recast - Video - Layer AI](https://layer.ai/models/minimax-h3-max-recast#:~:text=Reframe%20a%20video%20with%20MiniMax%20H3%20Max%2C,reference%20images.%20*%20VOID%20Video%20Inpainting.%20fal.) (layer)
- [MiniMax H3 Recast: AI Face & Character Replacement in Video](https://fuser.studio/models/minimax-h3-recast#:~:text=Supply%20up%20to%20four%20photos%20and%20they,photos.%20*%20Cuts%20and%20sound%20carried%20over.) (fuser)
- [MiniMax H3 參考素材生成影片實作指南 - DomoAI](https://www.domoai.app/zh-Hant/blog/minimax-h3-reference-to-video#:~:text=H3%20%E5%AE%98%E6%96%B9%E5%8F%83%E8%80%83%E7%B4%A0%E6%9D%90%E4%B8%8A%E9%99%90%20MiniMax%20%E7%9B%AE%E5%89%8D%E7%9A%84H3%20%E5%84%B2%E5%AD%98%E5%BA%AB%E5%92%8C%E6%A8%A1%E5%9E%8B%E6%AA%94%E6%A1%88%E5%88%97%E5%87%BA%E4%BA%86%E9%80%99%E4%BA%9B%E6%9C%AC%E6%A9%9FRef2VA%20%E9%99%90%E5%88%B6%EF%BC%9A%20*,%E7%A7%92%E3%80%82%20*%20%E6%9C%AC%E6%A9%9FRef2VA%20%E6%B7%B7%E5%90%88%E4%BD%BF%E7%94%A8%E6%99%82%EF%BC%8C%E5%AA%92%E9%AB%94%E6%AA%94%E6%A1%88%E7%B8%BD%E6%95%B8%E6%9C%80%E5%A4%9A12%20%E5%80%8B%E3%80%82%20*%20%E6%9C%AC%E6%A9%9F%E5%B7%A5%E4%BD%9C%E6%B5%81%E7%A8%8B%E4%B8%AD%E7%9A%84%E5%8F%83%E8%80%83%E9%9F%B3%E8%A8%8A%E5%BF%85%E9%A0%88%E6%90%AD%E9%85%8D%E5%9C%96%E7%89%87%E6%88%96%E5%BD%B1%E7%89%87%EF%BC%8C%E4%B8%8D%E8%83%BD%E6%98%AF%E5%94%AF%E4%B8%80%E7%9A%84%E5%AA%92%E9%AB%94%E8%BC%B8%E5%85%A5%E3%80%82) (domoai)
- [MiniMax H3 Video to Video: Character Swap Guide - WeShop AI](https://www.weshop.ai/solutions/models/mini-max-h3-video-to-video-character-swap-guide#:~:text=A%20front%20portrait%20alone%20is%20not%20enough,texture%20drift%2C%20extra%20objects%2C%20or%20new%20cuts.) (weshop)

## User:

> 12/10/2026 17:05:08

好的 接下來我想針對音訊的部分詳細 我知道有相關技術可以透過角色說話的樣本來訓練音色 可是我很好奇 像是角色聲音的部分基本上都可以收集到很長的段落 但問題是我想到 一般可能多數角色除了主角 可能一次台詞講話會比較多以外 基本上其他 而且如果是更不重要的角色 說話的次數以及每次說話的內容時長又會更短 不過從大量片段中 累積擷取該角色有說話的時段 我想最終的長度基本上應該等很夠 可是我想 這類情況很常發生 而且也不太可能會有一段角色講話 情緒聲音高低起伏明顯 然後時常也充足的台詞 更不用說講話時也會參雜背景音 那我想了解一般都是使用怎樣的模型技術方法 來處理這種長片段音訊拼接的內容 做前處理 以及後續要通常是怎樣給模型訓練 才能產生出 一個訓練完整的角色音色 可以說任何話

## Gemini:

> 12/10/2026 17:05:08 · 4 Hydrogen High

> **Thinking steps**
>
> **Assessed audio processing steps**
>
> Evaluated the audio preprocessing pipeline needed for training a voice cloning model on fragmented dialogue data from minor anime characters, determining that segmenting long clips and removing background noise will significantly improve output clarity and vocal fidelity.
>
> **Evaluated audio separation and voice activity detection**
>
> Selected Mel Band Roformer models to cleanly strip background music and sound effects from fragmented anime dialogue, while integrating Silero Voice Activity Detection to segment short audio clips accurately.
>
> **Configured speaker identification and loudness standards**
>
> Integrated CAM++ embeddings and cosine similarity filters to isolate target character lines from mixed anime audio, while applying UTMOS scoring and LUFS normalization to ensure consistent vocal quality and dynamics.
>
> **Assessed voice cloning features**
>
> Reviewed the capabilities of GPT-SoVITS in the current 2026 technical landscape, noting support for zero-shot synthesis from short audio samples, minimal fine-tuning requirements, integrated audio processing utilities, and decoupled control over timbre and emotional prosody.
>
> **Evaluated voice separation architectures**
>
> Examined advanced neural architectures like MossFormer2 and FRCRN for cleaning noisy anime dialogue, alongside speaker embedding extraction via CAM++ and precise audio chunking using Silero VAD to build clean training datasets.
>
> **Optimized voice fine-tuning pipelines**
>
> Integrated automated quality filtering using speech scoring models, loudness normalization to minus 23 LUFS, and emotional transcription via SenseVoice, while outlining cross speaker prosody transfer and RVC voice conversion techniques to overcome limited minor character dialogue duration.

處理動畫配角這類「散落各集、單句極短、夾雜 BGM 與音效、情緒起伏有限」的語音素材，業界與開源社群的標準做法**絕對不是**把所有片段無腦拼接成一條長音檔——因為不同場景的空間殘響、底噪與呼吸節奏完全不同，硬接會破壞語音模型的停頓預測與音高連續性。

正確的工程路徑是**「自動化洗音與聲紋撈取（建立乾淨的 2～8 秒切片庫）$\rightarrow$ 預訓練大模型少樣本微調（Few-Shot SFT）$\rightarrow$ 跨說話人情感遷移／RVC 演技驅動」**。透過這套管線，即使配角累計只有 **2～5 分鐘** 的平淡台詞，也能訓練出能講任何台詞、具備豐富情緒起伏的完整音色模型。

---

### 一、 前處理管線：如何從大雜燴中自動「洗出」配角純淨台詞？

要從整部動畫中自動化萃取特定配角的乾淨語音，通常會串接以下四道開源模型管線：

#### 1. 剝離 BGM、瞬態音效與環境殘響（Source Separation & Denoising） [sovits](https://sovits.cn/#:~:text=AI%20%E9%99%8D%E5%99%AA%E4%B8%8E%E6%A3%9A%E7%BA%A7%E9%9F%B3%E8%B4%A8%E4%BF%AE%E5%A4%8D%20%E9%92%88%E5%AF%B9%E6%99%AE%E9%80%9A%E7%94%A8%E6%88%B7%E5%BD%95%E9%9F%B3%E7%8E%AF%E5%A2%83%E5%B7%AE%E3%80%81%E8%AE%BE%E5%A4%87%E7%AE%80%E9%99%8B%E7%9A%84%E7%97%9B%E7%82%B9%EF%BC%8CGPT%2DSoVITS%E5%86%85%E7%BD%AE%E5%BC%BA%E5%A4%A7%E7%9A%84%E9%9F%B3%E9%A2%91%E9%A2%84%E5%A4%84%E7%90%86%E5%BC%95%E6%93%8E%E3%80%82%20%E6%88%91%E4%BB%AC%E4%B8%8D%E4%BB%85%E8%83%BD%E2%80%9C%E9%80%A0%E5%A3%B0%E2%80%9D%EF%BC%8C%E6%9B%B4%E8%83%BD%E2%80%9C%E4%BF%AE%E5%A3%B0%E2%80%9D%E3%80%82%20AI%20%E9%99%8D%E5%99%AA%E4%B8%8E%E4%BF%AE%E5%A4%8D%20*,%E8%87%AA%E5%AE%9A%E4%B9%89%E8%AF%AD%E9%80%9F%E5%BF%AB%E6%85%A2%EF%BC%8C%E8%AE%A9AI%20%E8%A1%A8%E8%BE%BE%E6%9B%B4%E8%87%AA%E7%84%B6%E3%80%82%20*%20%F0%9F%92%8E%20%E9%AB%98%E6%B8%85%E8%BE%93%E5%87%BA%20%E5%8E%9F%E7%94%9F%E6%94%AF%E6%8C%8148kHz%20%E9%87%87%E6%A0%B7%E7%8E%87%EF%BC%8C%E8%A7%A3%E5%86%B3%E9%97%B7%E9%9F%B3%E4%B8%8E%E9%87%91%E5%B1%9E%E9%9F%B3%E9%97%AE%E9%A2%98%E3%80%82)
動畫音軌最難處理的不是背景音樂，而是打鬥聲、風聲、腳步聲等**瞬態音效（SFX）**與室內回音： [sovits](https://sovits.cn/#:~:text=AI%20%E9%99%8D%E5%99%AA%E4%B8%8E%E6%A3%9A%E7%BA%A7%E9%9F%B3%E8%B4%A8%E4%BF%AE%E5%A4%8D%20%E9%92%88%E5%AF%B9%E6%99%AE%E9%80%9A%E7%94%A8%E6%88%B7%E5%BD%95%E9%9F%B3%E7%8E%AF%E5%A2%83%E5%B7%AE%E3%80%81%E8%AE%BE%E5%A4%87%E7%AE%80%E9%99%8B%E7%9A%84%E7%97%9B%E7%82%B9%EF%BC%8CGPT%2DSoVITS%E5%86%85%E7%BD%AE%E5%BC%BA%E5%A4%A7%E7%9A%84%E9%9F%B3%E9%A2%91%E9%A2%84%E5%A4%84%E7%90%86%E5%BC%95%E6%93%8E%E3%80%82%20%E6%88%91%E4%BB%AC%E4%B8%8D%E4%BB%85%E8%83%BD%E2%80%9C%E9%80%A0%E5%A3%B0%E2%80%9D%EF%BC%8C%E6%9B%B4%E8%83%BD%E2%80%9C%E4%BF%AE%E5%A3%B0%E2%80%9D%E3%80%82%20AI%20%E9%99%8D%E5%99%AA%E4%B8%8E%E4%BF%AE%E5%A4%8D%20*,%E8%87%AA%E5%AE%9A%E4%B9%89%E8%AF%AD%E9%80%9F%E5%BF%AB%E6%85%A2%EF%BC%8C%E8%AE%A9AI%20%E8%A1%A8%E8%BE%BE%E6%9B%B4%E8%87%AA%E7%84%B6%E3%80%82%20*%20%F0%9F%92%8E%20%E9%AB%98%E6%B8%85%E8%BE%93%E5%87%BA%20%E5%8E%9F%E7%94%9F%E6%94%AF%E6%8C%8148kHz%20%E9%87%87%E6%A0%B7%E7%8E%87%EF%BC%8C%E8%A7%A3%E5%86%B3%E9%97%B7%E9%9F%B3%E4%B8%8E%E9%87%91%E5%B1%9E%E9%9F%B3%E9%97%AE%E9%A2%98%E3%80%82)
* **第一層（去音樂）：** 使用 **UVR5** 或命令列工具 `audio-separator`，載入 **BS-Roformer** 或 **Mel-Band Roformer** 模型，將原音軌精準分離出「人聲（Vocals）」與「伴奏（Instrumental）」。 [gpt-sovits](https://gpt-sovits.com/#:~:text=Complete%20graphical%20panel%20for%20vocal%20accompaniment%20separation,high%2Dthroughput%20pipelines%2C%20mobile%20integrations%2C%20or%20cloud%20services.)
* **第二層（去音效與去混響）：** 剝離音樂後，殘留的爆炸低頻或房間回音會導致訓練出的聲音帶有「電音感」或「空洞感」。此時可串接 **ClearerVoice-Studio**（內建 `FRCRN` 降噪與 `MossFormer2` 語音分離模型） 或 **DeepFilterNet3** 濾除非人聲的瞬態雜訊，並過一層 `UVR-DeEcho-DeReverb` 消除空間殘響。 [sovits](https://sovits.cn/#:~:text=AI%20%E9%99%8D%E5%99%AA%E4%B8%8E%E6%A3%9A%E7%BA%A7%E9%9F%B3%E8%B4%A8%E4%BF%AE%E5%A4%8D%20%E9%92%88%E5%AF%B9%E6%99%AE%E9%80%9A%E7%94%A8%E6%88%B7%E5%BD%95%E9%9F%B3%E7%8E%AF%E5%A2%83%E5%B7%AE%E3%80%81%E8%AE%BE%E5%A4%87%E7%AE%80%E9%99%8B%E7%9A%84%E7%97%9B%E7%82%B9%EF%BC%8CGPT%2DSoVITS%E5%86%85%E7%BD%AE%E5%BC%BA%E5%A4%A7%E7%9A%84%E9%9F%B3%E9%A2%91%E9%A2%84%E5%A4%84%E7%90%86%E5%BC%95%E6%93%8E%E3%80%82%20%E6%88%91%E4%BB%AC%E4%B8%8D%E4%BB%85%E8%83%BD%E2%80%9C%E9%80%A0%E5%A3%B0%E2%80%9D%EF%BC%8C%E6%9B%B4%E8%83%BD%E2%80%9C%E4%BF%AE%E5%A3%B0%E2%80%9D%E3%80%82%20AI%20%E9%99%8D%E5%99%AA%E4%B8%8E%E4%BF%AE%E5%A4%8D%20*,%E8%87%AA%E5%AE%9A%E4%B9%89%E8%AF%AD%E9%80%9F%E5%BF%AB%E6%85%A2%EF%BC%8C%E8%AE%A9AI%20%E8%A1%A8%E8%BE%BE%E6%9B%B4%E8%87%AA%E7%84%B6%E3%80%82%20*%20%F0%9F%92%8E%20%E9%AB%98%E6%B8%85%E8%BE%93%E5%87%BA%20%E5%8E%9F%E7%94%9F%E6%94%AF%E6%8C%8148kHz%20%E9%87%87%E6%A0%B7%E7%8E%87%EF%BC%8C%E8%A7%A3%E5%86%B3%E9%97%B7%E9%9F%B3%E4%B8%8E%E9%87%91%E5%B1%9E%E9%9F%B3%E9%97%AE%E9%A2%98%E3%80%82)
* **第三層（頻寬修復）：** 動畫壓縮常導致 16kHz 以上高頻流失，可用 ClearerVoice 的 **Speech Super-Resolution**（或 `Apollo` 模型）將音質還原至 **48kHz** 採樣率，保留齒音與氣音細節。 [GitHub](https://github.com/modelscope/ClearerVoice-Studio#:~:text=*%20%5B2025.1%5D%20ClearVoice%20now%20offers%20speech%20super%2Dresolution%2C,can%20be%20downloaded%20from%20HuggingFace%20and%20ModelScope.)

#### 2. 語音端點切分與重疊分離（VAD & Overlap Separation）
* **自然斷句切片：** 使用 **Silero VAD** 或 **FSMN-VAD** 偵測語音活動區間，在角色的自然換氣與停頓處切分音檔，將整集音訊切成 **1.5～8 秒** 的獨立短句（強制設定前後保留 `0.2～0.3 秒` 靜音緩衝，避免切斷字首或字尾氣音）。
* **多人同時講話處理：** 若兩名角色同時開口，可透過 **MossFormer2** 進行雙說話人盲源分離，將重疊語音拆成兩條獨立音軌。 [AI/TLDR](https://ai-tldr.dev/tools/gpt-sovits/#:~:text=Local%2Dfirst%20voice%20studio%20that%20clones%20a%20voice,phones%20to%20servers.%20Coqui%20TTS.%20%E2%98%85%2046.3k.)

#### 3. 目標配角聲紋自動篩選（Target Speaker Extraction） [GitHub](https://github.com/modelscope/ClearerVoice-Studio#:~:text=About.%20An%20AI%2DPowered%20Speech%20Processing%20Toolkit%20and,Enhancement%2C%20Separation%2C%20and%20Target%20Speaker%20Extraction%2C%20etc.)
配角台詞分散在幾十集裡，靠人工聽寫剪輯效率太低。標準做法是利用**聲紋比對（Speaker Verification）**：
1. 先人工從動畫中挑出該配角 **1～2 句最乾淨無雜音的「錨點音檔（Anchor）」**。
2. 使用阿里達摩院開源的 **3D-Speaker（`CAM++` 模型）** 或 **WeSpeaker**，提取錨點音檔的 192 維聲紋特徵向量（Speaker Embedding）。
3. 讓腳本自動掃描全劇切出來的數千條語音切片，計算每條切片與錨點向量的**餘弦相似度（Cosine Similarity）**，設定閾值（例如 `> 0.70`），即可全自動把該配角的台詞全部撈進專屬資料夾，誤差率極低。

#### 4. 自動化品質淘汰、響度統一與標註（Auto-QC & Labeling）
* **無參考音質過濾：** 使用 **SpeechScore（`DNSMOS` / `UTMOS`）** 對每條切片進行客觀音質打分，自動丟棄殘留爆破噪音、破音或含糊不清的廢片。
* **響度歸一化：** 使用 `pyloudnorm` 或 `ffmpeg-normalize` 將所有切片統一標準化至 **`-23 LUFS`**，消除遠景小聲說話與近景大聲說話的音量落差，同時保留語調動態。
* **語音轉文字＋情緒標籤：** 使用 **FunASR（`SenseVoice-Small`）** 或 **Whisper-large-v3-turbo** 自動產出對應文本。`SenseVoice` 的優勢在於除了轉錄文字，還會同步輸出 `<|HAPPY|>`、`<|ANGRY|>`、`<|SAD|>` 等情緒標籤與呼吸事件標記，直接生成訓練所需的 `.list` 標註檔。 [AI/TLDR](https://ai-tldr.dev/tools/gpt-sovits/#:~:text=A%20local%2Dfirst%20desktop%20voice%20studio%20that%20clones,one%20minute%20of%20audio.%20Voicebox.%20%E2%98%85%2061.7k.)

---

### 二、 訓練策略：素材總長短、情緒平淡，如何訓練出「能說任何話」的音色？

收集到幾十條洗乾淨的 2～8 秒短句後，並不需要把它們接成長音檔，而是直接以**「切片庫（Dataset）」**的形式餵給現代少樣本語音模型。針對配角「總時長偏短」與「缺乏大喜大悲」兩大痛點，有三種核心解決技術：

#### 1. 預訓練底座微調（Few-Shot SFT / LoRA） [NexusAi](https://www.nexusai-tech.com/zh-Hant/ai-apps/gpt-sovits-few-shot-voice-cloning-and-cross-lingual-tts-webui#:~:text=%E9%81%B8%E6%93%87Windows%20%E9%9B%86%E6%88%90%E5%8C%85%E4%BB%A5%E7%8D%B2%E5%BE%97%E6%9C%80%E7%B0%A1%E5%96%AE%E7%9A%84%E5%95%9F%E5%8B%95%E6%96%B9%E5%BC%8F%EF%BC%8C%E6%88%96%E5%9C%A8Linux%E3%80%81macOS%20%E6%88%96Windows%20%E4%B8%8A%E9%80%9A%E9%81%8EConda%20%E5%AE%89%E8%A3%9D%E3%80%82%20Docker%20Compose,%E4%B8%8B%E8%BC%89%E6%89%80%E9%9C%80%E7%9A%84%E9%A0%90%E8%A8%93%E7%B7%B4%E6%AA%A2%E6%9F%A5%E9%BB%9E%EF%BC%8C%E7%84%B6%E5%BE%8C%E6%89%93%E9%96%8BWebUI%20%E6%BA%96%E5%82%99%E6%95%B8%E6%93%9A%EF%BC%9A%E5%88%86%E9%9B%A2%E4%BA%BA%E8%81%B2%E3%80%81%E5%88%86%E6%AE%B5%E9%95%B7%E9%8C%84%E9%9F%B3%E3%80%81%E8%87%AA%E5%8B%95%E8%BD%89%E9%8C%84%E6%A8%99%E8%A8%BB%E3%80%82%20%E5%B0%8D%E6%96%BC%E5%B0%91%E9%87%8F%E6%A8%A3%E6%9C%AC%EF%BC%8C%E7%B2%BE%E9%81%B8%E7%B4%84%E4%B8%80%E5%88%86%E9%90%98%E7%9A%84%E4%B9%BE%E6%B7%A8%E7%89%87%E6%AE%B5%EF%BC%8C%E9%96%8B%E5%A7%8B%E5%BE%AE%E8%AA%BF%E4%B8%A6%E7%9B%A3%E6%8E%A7%E6%AA%A2%E6%9F%A5%E9%BB%9E%E3%80%82%20%E4%BD%BF%E7%94%A8%E6%8E%A8%E7%90%86%E4%BB%8B%E9%9D%A2%E9%81%B8%E6%93%87%E5%8F%83%E8%80%83%E3%80%81%E8%BC%B8%E5%85%A5%E6%96%87%E6%9C%AC%E3%80%81%E9%81%B8%E6%93%87%E8%AA%9E%E8%A8%80%E4%B8%A6%E6%B8%B2%E6%9F%93%E9%9F%B3%E9%A0%BB%E3%80%82%20%E7%89%88%E6%9C%AC%E5%8C%96%E6%A8%A1%E5%9E%8B%E7%B3%BB%E5%88%97%E5%85%81%E8%A8%B1%E5%9C%A8%E7%A9%A9%E5%AE%9A%E6%80%A7%E3%80%81%E4%BF%9D%E7%9C%9F%E5%BA%A6%E5%92%8C%E9%80%9F%E5%BA%A6%E9%96%93%E9%81%B8%E6%93%87%E6%AC%8A%E8%A1%A1%E3%80%82%20NexusAi%3A%20%E4%B8%80%E5%88%86%E9%90%98%E5%BE%AE%E8%AA%BF%E4%BD%BF%E9%AB%98%E5%93%81%E8%B3%AA%E8%B7%A8%E8%AA%9E%E8%A8%80%E8%AA%9E%E9%9F%B3%E5%85%8B%E9%9A%86%E5%9C%A8%E6%97%A5%E5%B8%B8%E7%A1%AC%E9%AB%94%E4%B8%8A%E6%88%90%E7%82%BA%E5%8F%AF%E8%83%BD%E3%80%82)
現代開源 TTS 模型（如 **GPT-SoVITS v4/v5**、**CosyVoice 2/3**、**Fish Speech / OpenAudio**）已經在數十萬小時的多說話人語料上學會了語言發音規律、重音轉折與停頓呼吸。 [AI/TLDR](https://ai-tldr.dev/tools/gpt-sovits/#:~:text=A%20local%2Dfirst%20desktop%20voice%20studio%20that%20clones,one%20minute%20of%20audio.%20Voicebox.%20%E2%98%85%2061.7k.)
* **訓練方式：** 將洗好的切片庫（總長約 **2～10 分鐘** 即可）與轉錄文本輸入微調管線。模型會對所有切片提取平均說話人向量（`spk2embedding`），並微調聲學解碼器（SoVITS / Flow Matching）與語義預測器（GPT / LLM）權重。 [sovits](https://sovits.cn/#:~:text=%E8%B7%A8%E8%AF%AD%E7%A7%8D%E5%90%88%E6%88%90%EF%BC%9A%E4%B8%80%E7%A7%8D%E5%A3%B0%E7%BA%BF%E7%95%85%E8%A1%8C%E5%A4%9A%E8%AF%AD%E8%A8%80%20GPT%2DSoVITS%E7%AA%81%E7%A0%B4%E4%BA%86%E8%AF%AD%E8%A8%80%E5%A3%81%E5%9E%92%E3%80%82%20%E6%82%A8%E5%8F%AF%E4%BB%A5%E4%BD%BF%E7%94%A8%E4%B8%AD%E6%96%87%E9%9F%B3%E8%89%B2%E6%B5%81%E7%95%85%E6%9C%97%E8%AF%BB%E8%8B%B1%E6%96%87%EF%BC%8C%E4%B9%9F%E5%8F%AF%E4%BB%A5%E7%94%A8%E8%8B%B1%E6%96%87%E9%9F%B3%E8%89%B2%E6%9C%97%E8%AF%B5%E5%94%90%E8%AF%97%E3%80%82%20%E4%B8%80%E7%A7%8D%E5%A3%B0%E7%BA%BF%EF%BC%8C%E7%95%85%E8%A1%8C%E5%A4%9A%E7%A7%8D%E8%AF%AD%E8%A8%80%20%E6%94%AF%E6%8C%81%E6%99%AE%E9%80%9A%E8%AF%9D%E3%80%81%E8%8B%B1%E8%AF%AD%E3%80%81%E6%97%A5%E8%AF%AD%E4%BB%A5%E5%8F%8A%E5%9B%9B%E5%B7%9D%E8%AF%9D%E3%80%81%E4%B8%9C%E5%8C%97%E8%AF%9D%E3%80%81%E6%B2%B3%E5%8D%97%E8%AF%9D%E7%AD%89%E5%A4%9A%E7%A7%8D%E6%96%B9%E8%A8%80%EF%BC%8C%E8%B7%A8%E8%AF%AD%E7%A7%8D%E6%9C%97%E8%AF%BB%E4%BE%9D%E7%84%B6%E9%80%9A%E9%A1%BA%E8%87%AA%E7%84%B6%E3%80%82%20%E6%99%AE%E9%80%9A%E8%AF%9DEnglish%E6%97%A5%E6%9C%AC%E8%AA%9E%E5%9B%9B%E5%B7%9D%E8%AF%9D%E4%B8%9C%E5%8C%97%E8%AF%9D%E6%B2%B3%E5%8D%97%E8%AF%9D%E7%B2%A4%E8%AF%AD%E6%9B%B4%E5%A4%9A%E6%96%B9%E8%A8%80%E2%80%A6%20%E6%9F%A5%E7%9C%8B%E5%A4%9A%E8%AF%AD%E8%A8%80%E6%BC%94%E7%A4%BA%E2%86%92,%E5%A4%9A%E9%9F%B3%E5%AD%97%E6%B6%88%E6%AD%A7%20%E9%93%B6%E8%A1%8Ch%C3%A1ngvs%E8%A1%8C%E8%B5%B0x%C3%ADng%E4%B8%8A%E4%B8%8B%E6%96%87%E8%87%AA%E5%8A%A8%E5%88%A4%E5%88%AB%20%E9%87%8D%E9%87%8Fli%C3%A0ngvs%E9%87%8D%E5%A4%8Dch%C3%B3ng%E4%B8%8A%E4%B8%8B%E6%96%87%E8%87%AA%E5%8A%A8%E5%88%A4%E5%88%AB%20%E9%9F%B5%E5%BE%8B%E9%A2%84%E6%B5%8B%EF%BC%9A%E5%9F%BA%E4%BA%8EGPT%20%E5%A4%A7%E6%A8%A1%E5%9E%8B%E9%A2%84%E6%B5%8B%E9%95%BF%E6%96%87%E6%9C%AC%E7%9A%84%E5%81%9C%E9%A1%BF%E4%B8%8E%E9%87%8D%E9%9F%B3%EF%BC%8C%E4%BD%BF%E8%B7%A8%E8%AF%AD%E7%A7%8D%E6%9C%97%E8%AF%BB%E4%BE%9D%E7%84%B6%E9%80%9A%E9%A1%BA%E8%87%AA%E7%84%B6%E3%80%82%20DEVELOPER%20API.)
* **關鍵原則：** 寧缺勿濫。**2 分鐘極度乾淨的切片，微調效果遠勝 20 分鐘帶有殘留背景音的素材**；微調步數（Epochs）不宜過高（通常 GPT 訓練 8～15 輪、SoVITS 訓練 8～12 輪），否則模型會過度擬合（Overfitting）配角原本平淡的語調，導致新台詞唸起來像機器人。

#### 2. 解決配角「缺乏激烈情緒」的三大技法
如果配角在原作中從沒哭過或吼過，微調後的模型在唸激動台詞時仍可能偏平淡。這時可透過以下三種開源技術補齊「演技」：

* **技法 A：跨說話人情感遷移（Cross-Speaker Prosody Transfer）**
  **GPT-SoVITS** 與 **CosyVoice 3** 都具備「音色與韻律解耦」特性。 [gpt-sovits](https://gpt-sovits.com/#:~:text=Perform%20inference%20across%20languages%20without%20training.%20Input,CPU%2Doptimized%20extensions%20available%20for%20edge%20device%20integration.) 在生成語音（推理）階段，你載入的是**配角微調後的模型權重（鎖定音色）**，但「參考音訊（Reference Audio）」欄位卻可以放入**另一個演技浮誇的角色（或你自己錄製）的 3～5 秒哭喊／憤怒片段**。模型會抽取參考音訊的音高曲線、語速急促度與顫音，套用配角的聲線把任何新台詞演繹出來。 [sovits](https://sovits.cn/#:~:text=%E8%B7%A8%E8%AF%AD%E7%A7%8D%E5%90%88%E6%88%90%EF%BC%9A%E4%B8%80%E7%A7%8D%E5%A3%B0%E7%BA%BF%E7%95%85%E8%A1%8C%E5%A4%9A%E8%AF%AD%E8%A8%80%20GPT%2DSoVITS%E7%AA%81%E7%A0%B4%E4%BA%86%E8%AF%AD%E8%A8%80%E5%A3%81%E5%9E%92%E3%80%82%20%E6%82%A8%E5%8F%AF%E4%BB%A5%E4%BD%BF%E7%94%A8%E4%B8%AD%E6%96%87%E9%9F%B3%E8%89%B2%E6%B5%81%E7%95%85%E6%9C%97%E8%AF%BB%E8%8B%B1%E6%96%87%EF%BC%8C%E4%B9%9F%E5%8F%AF%E4%BB%A5%E7%94%A8%E8%8B%B1%E6%96%87%E9%9F%B3%E8%89%B2%E6%9C%97%E8%AF%B5%E5%94%90%E8%AF%97%E3%80%82%20%E4%B8%80%E7%A7%8D%E5%A3%B0%E7%BA%BF%EF%BC%8C%E7%95%85%E8%A1%8C%E5%A4%9A%E7%A7%8D%E8%AF%AD%E8%A8%80%20%E6%94%AF%E6%8C%81%E6%99%AE%E9%80%9A%E8%AF%9D%E3%80%81%E8%8B%B1%E8%AF%AD%E3%80%81%E6%97%A5%E8%AF%AD%E4%BB%A5%E5%8F%8A%E5%9B%9B%E5%B7%9D%E8%AF%9D%E3%80%81%E4%B8%9C%E5%8C%97%E8%AF%9D%E3%80%81%E6%B2%B3%E5%8D%97%E8%AF%9D%E7%AD%89%E5%A4%9A%E7%A7%8D%E6%96%B9%E8%A8%80%EF%BC%8C%E8%B7%A8%E8%AF%AD%E7%A7%8D%E6%9C%97%E8%AF%BB%E4%BE%9D%E7%84%B6%E9%80%9A%E9%A1%BA%E8%87%AA%E7%84%B6%E3%80%82%20%E6%99%AE%E9%80%9A%E8%AF%9DEnglish%E6%97%A5%E6%9C%AC%E8%AA%9E%E5%9B%9B%E5%B7%9D%E8%AF%9D%E4%B8%9C%E5%8C%97%E8%AF%9D%E6%B2%B3%E5%8D%97%E8%AF%9D%E7%B2%A4%E8%AF%AD%E6%9B%B4%E5%A4%9A%E6%96%B9%E8%A8%80%E2%80%A6%20%E6%9F%A5%E7%9C%8B%E5%A4%9A%E8%AF%AD%E8%A8%80%E6%BC%94%E7%A4%BA%E2%86%92,%E5%A4%9A%E9%9F%B3%E5%AD%97%E6%B6%88%E6%AD%A7%20%E9%93%B6%E8%A1%8Ch%C3%A1ngvs%E8%A1%8C%E8%B5%B0x%C3%ADng%E4%B8%8A%E4%B8%8B%E6%96%87%E8%87%AA%E5%8A%A8%E5%88%A4%E5%88%AB%20%E9%87%8D%E9%87%8Fli%C3%A0ngvs%E9%87%8D%E5%A4%8Dch%C3%B3ng%E4%B8%8A%E4%B8%8B%E6%96%87%E8%87%AA%E5%8A%A8%E5%88%A4%E5%88%AB%20%E9%9F%B5%E5%BE%8B%E9%A2%84%E6%B5%8B%EF%BC%9A%E5%9F%BA%E4%BA%8EGPT%20%E5%A4%A7%E6%A8%A1%E5%9E%8B%E9%A2%84%E6%B5%8B%E9%95%BF%E6%96%87%E6%9C%AC%E7%9A%84%E5%81%9C%E9%A1%BF%E4%B8%8E%E9%87%8D%E9%9F%B3%EF%BC%8C%E4%BD%BF%E8%B7%A8%E8%AF%AD%E7%A7%8D%E6%9C%97%E8%AF%BB%E4%BE%9D%E7%84%B6%E9%80%9A%E9%A1%BA%E8%87%AA%E7%84%B6%E3%80%82%20DEVELOPER%20API.)
* **技法 B：TTS / 真人演技 ＋ RVC 雙階段變聲（最適合極端情緒）**
  對於仰天長嘯、崩潰大哭或戰鬥嘶吼等極端情緒，純文字轉語音（TTS）很容易破音。此時可以用洗出來的 3～5 分鐘配角切片，另外訓練一個 **RVC v2（搭配 `RMVPE` 音高提取器）** 模型。製作台詞時，先由你本人用麥克風演出情緒（或用高表現力聲線生成底音），再透過 RVC 轉換音色——這能 **100% 保留真人的情緒張力與換氣細節**，只替換成配角的聲帶共鳴。
* **技法 C：合成資料自舉擴增（Synthetic Data Bootstrapping）**
  若配角素材實在太少（例如全劇只有 1 分鐘），可先用 Zero-Shot 模型搭配不同情緒參考音，生成一批該配角講各種喜怒哀樂台詞的合成音檔，再用 **`CAM++` 聲紋相似度（> 0.75）＋ `UTMOS` 音質分** 篩選出最像且無雜音的樣本，混入原始資料集中進行二次微調，強行幫配角補齊不同音域與情緒光譜。 [gpt-sovits](https://gpt-sovits.com/#:~:text=*%20Few%2Dshot%20Training.%20Fine%2Dtune%20acoustic%20models%20with,structural%20prosody.%20*%20WebUI%20%26%20Tool%20Suite.)

---

### 三、 依配角可用素材總時長選擇最佳路線

| 洗淨後累計有效時長 | 推薦技術路線 | 訓練與推理重點 |
| :--- | :--- | :--- |
| **30 秒 ～ 1 分鐘**<br>（極龍套角色） | **Zero-Shot 零樣本推理**<br>（CosyVoice 3 / Fish Speech / GPT-SoVITS v5） | 不需微調權重，直接挑選最乾淨的 5～10 秒切片作為參考音訊，搭配多情緒參考音進行跨說話人驅動。 |
| **2 ～ 10 分鐘**<br>（一般常見配角） | **GPT-SoVITS / CosyVoice 少樣本微調 ＋ RVC 輔助** | 最具性價比的甜蜜點。微調後音色還原度可達 95% 以上；日常對話直接用 TTS 生成，極端情緒台詞走 RVC 轉換。 |
| **15 分鐘以上**<br>（重要配角／主角群） | **完整 SFT 微調 ＋ 情緒分桶控制** | 依 `SenseVoice` 標註的情緒標籤將訓練集分桶（平靜／激動／悲傷），推理時可直接指定情緒參考池生成長篇獨白。 |

## Sources
- [GPTsovits官网-极致在线AI配音、声音克隆平台](https://sovits.cn/#:~:text=AI%20%E9%99%8D%E5%99%AA%E4%B8%8E%E6%A3%9A%E7%BA%A7%E9%9F%B3%E8%B4%A8%E4%BF%AE%E5%A4%8D%20%E9%92%88%E5%AF%B9%E6%99%AE%E9%80%9A%E7%94%A8%E6%88%B7%E5%BD%95%E9%9F%B3%E7%8E%AF%E5%A2%83%E5%B7%AE%E3%80%81%E8%AE%BE%E5%A4%87%E7%AE%80%E9%99%8B%E7%9A%84%E7%97%9B%E7%82%B9%EF%BC%8CGPT%2DSoVITS%E5%86%85%E7%BD%AE%E5%BC%BA%E5%A4%A7%E7%9A%84%E9%9F%B3%E9%A2%91%E9%A2%84%E5%A4%84%E7%90%86%E5%BC%95%E6%93%8E%E3%80%82%20%E6%88%91%E4%BB%AC%E4%B8%8D%E4%BB%85%E8%83%BD%E2%80%9C%E9%80%A0%E5%A3%B0%E2%80%9D%EF%BC%8C%E6%9B%B4%E8%83%BD%E2%80%9C%E4%BF%AE%E5%A3%B0%E2%80%9D%E3%80%82%20AI%20%E9%99%8D%E5%99%AA%E4%B8%8E%E4%BF%AE%E5%A4%8D%20*,%E8%87%AA%E5%AE%9A%E4%B9%89%E8%AF%AD%E9%80%9F%E5%BF%AB%E6%85%A2%EF%BC%8C%E8%AE%A9AI%20%E8%A1%A8%E8%BE%BE%E6%9B%B4%E8%87%AA%E7%84%B6%E3%80%82%20*%20%F0%9F%92%8E%20%E9%AB%98%E6%B8%85%E8%BE%93%E5%87%BA%20%E5%8E%9F%E7%94%9F%E6%94%AF%E6%8C%8148kHz%20%E9%87%87%E6%A0%B7%E7%8E%87%EF%BC%8C%E8%A7%A3%E5%86%B3%E9%97%B7%E9%9F%B3%E4%B8%8E%E9%87%91%E5%B1%9E%E9%9F%B3%E9%97%AE%E9%A2%98%E3%80%82) (sovits)
- [GPT-SoVITS - Advanced Few-Shot Voice Cloning & TTS Platform](https://gpt-sovits.com/#:~:text=Complete%20graphical%20panel%20for%20vocal%20accompaniment%20separation,high%2Dthroughput%20pipelines%2C%20mobile%20integrations%2C%20or%20cloud%20services.) (gpt-sovits)
- [GitHub - modelscope/ClearerVoice-Studio: An AI-Powered Speech](https://github.com/modelscope/ClearerVoice-Studio#:~:text=*%20%5B2025.1%5D%20ClearVoice%20now%20offers%20speech%20super%2Dresolution%2C,can%20be%20downloaded%20from%20HuggingFace%20and%20ModelScope.) (github)
- [GPT-SoVITS: Few-Shot Voice Cloning & TTS WebUI \| AI/TLDR](https://ai-tldr.dev/tools/gpt-sovits/#:~:text=Local%2Dfirst%20voice%20studio%20that%20clones%20a%20voice,phones%20to%20servers.%20Coqui%20TTS.%20%E2%98%85%2046.3k.) (ai-tldr)
- [GPT-SoVITS：少量樣本語音克隆與跨語言TTS WebUI \| NexusAi](https://www.nexusai-tech.com/zh-Hant/ai-apps/gpt-sovits-few-shot-voice-cloning-and-cross-lingual-tts-webui#:~:text=%E9%81%B8%E6%93%87Windows%20%E9%9B%86%E6%88%90%E5%8C%85%E4%BB%A5%E7%8D%B2%E5%BE%97%E6%9C%80%E7%B0%A1%E5%96%AE%E7%9A%84%E5%95%9F%E5%8B%95%E6%96%B9%E5%BC%8F%EF%BC%8C%E6%88%96%E5%9C%A8Linux%E3%80%81macOS%20%E6%88%96Windows%20%E4%B8%8A%E9%80%9A%E9%81%8EConda%20%E5%AE%89%E8%A3%9D%E3%80%82%20Docker%20Compose,%E4%B8%8B%E8%BC%89%E6%89%80%E9%9C%80%E7%9A%84%E9%A0%90%E8%A8%93%E7%B7%B4%E6%AA%A2%E6%9F%A5%E9%BB%9E%EF%BC%8C%E7%84%B6%E5%BE%8C%E6%89%93%E9%96%8BWebUI%20%E6%BA%96%E5%82%99%E6%95%B8%E6%93%9A%EF%BC%9A%E5%88%86%E9%9B%A2%E4%BA%BA%E8%81%B2%E3%80%81%E5%88%86%E6%AE%B5%E9%95%B7%E9%8C%84%E9%9F%B3%E3%80%81%E8%87%AA%E5%8B%95%E8%BD%89%E9%8C%84%E6%A8%99%E8%A8%BB%E3%80%82%20%E5%B0%8D%E6%96%BC%E5%B0%91%E9%87%8F%E6%A8%A3%E6%9C%AC%EF%BC%8C%E7%B2%BE%E9%81%B8%E7%B4%84%E4%B8%80%E5%88%86%E9%90%98%E7%9A%84%E4%B9%BE%E6%B7%A8%E7%89%87%E6%AE%B5%EF%BC%8C%E9%96%8B%E5%A7%8B%E5%BE%AE%E8%AA%BF%E4%B8%A6%E7%9B%A3%E6%8E%A7%E6%AA%A2%E6%9F%A5%E9%BB%9E%E3%80%82%20%E4%BD%BF%E7%94%A8%E6%8E%A8%E7%90%86%E4%BB%8B%E9%9D%A2%E9%81%B8%E6%93%87%E5%8F%83%E8%80%83%E3%80%81%E8%BC%B8%E5%85%A5%E6%96%87%E6%9C%AC%E3%80%81%E9%81%B8%E6%93%87%E8%AA%9E%E8%A8%80%E4%B8%A6%E6%B8%B2%E6%9F%93%E9%9F%B3%E9%A0%BB%E3%80%82%20%E7%89%88%E6%9C%AC%E5%8C%96%E6%A8%A1%E5%9E%8B%E7%B3%BB%E5%88%97%E5%85%81%E8%A8%B1%E5%9C%A8%E7%A9%A9%E5%AE%9A%E6%80%A7%E3%80%81%E4%BF%9D%E7%9C%9F%E5%BA%A6%E5%92%8C%E9%80%9F%E5%BA%A6%E9%96%93%E9%81%B8%E6%93%87%E6%AC%8A%E8%A1%A1%E3%80%82%20NexusAi%3A%20%E4%B8%80%E5%88%86%E9%90%98%E5%BE%AE%E8%AA%BF%E4%BD%BF%E9%AB%98%E5%93%81%E8%B3%AA%E8%B7%A8%E8%AA%9E%E8%A8%80%E8%AA%9E%E9%9F%B3%E5%85%8B%E9%9A%86%E5%9C%A8%E6%97%A5%E5%B8%B8%E7%A1%AC%E9%AB%94%E4%B8%8A%E6%88%90%E7%82%BA%E5%8F%AF%E8%83%BD%E3%80%82) (nexusai-tech)

## User:

> 12/10/2026 17:11:05

好的 所以這樣來說 假設某個配角 他在動畫中 有一定出現次數 但每次說話台詞都很少 這樣的話 是不是我們透過相關技術方法 蒐集全部的片段 後續的模型來處理等 他其實可以使用很多種不同方式技巧來處理我這個大雜燴音檔 例如可能自己重組順序 做各種調整 然後最終產生出適合訓練的最終音訊等 我這樣的理解是正確的嗎 因為可以的話 是不是代表 我們的音訊檔案可以經過很多很好的不同技術的處理 來讓他能成為真正訓練的材料

## Gemini:

> 12/10/2026 17:11:05 · 4 Hydrogen High

> **Thinking steps**
>
> **Evaluated sample audio constraints**
>
> Analyzed the acoustic requirements for minor anime characters, determining that short, variable dialogue fragments require segmenting audio files strictly by silence thresholds to isolate clean phonemes without overlapping background music.
>
> **Validated dataset pipeline transformation**
>
> Confirmed that modern audio pipelines automatically clean and restructure chaotic supporting character clips through acoustic environment unification and smart clip concatenation rather than physical file stitching.
>
> **Deduplicated repetitive audio clips**
>
> Removed redundant phonetic samples and applied pitch-preserving speed perturbation alongside confidence-weighted curriculum learning to prevent overfitting and ensure balanced acoustic diversity across the pipeline.

你的理解**完全正確**。現代語音 AI 的資料工程核心，就是把一整包雜亂無章的「原始大雜燴音檔」，透過全自動化的演算法管線進行清洗、拆解、重組與標準化，最終提煉成媲美錄音室等級的「黃金訓練集」，完全不需要人工一段一段手動剪輯。

只要把這套資料加工管線搭好，你只需要把整部動畫的音軌丟進去，系統就能自動幫任何一位配角產出可直接訓練的標準資料集。背後具體是透過以下兩大類「重組與加工技術」辦到的：

---

### 一、 什麼是「自動重組順序」？演算法的三種重組策略

你提到的「模型自己重組順序」，在工程上並不是把所有片段無腦首尾相接成一條 10 分鐘的長音檔（那樣會產生突兀的換氣與底噪跳變），而是透過演算法進行**智慧重編排**：

1. **過短碎片的「聲學匹配拼接（Smart Merging）」：**
   配角常有「是！」「納尼？」「可惡！」這類小於 1.5 秒的單字句，太短會讓模型學不到語調的連貫性。前處理腳本會自動從大雜燴中挑出**底噪與音高相近**的 2～3 個短句，在中間插入精準計算的 `0.3～0.5 秒` 自然停頓（Silence Padding），將它們拼成一條 `4～6 秒` 的標準訓練長度。
2. **打破集數時間軸的「聲學與情緒分桶（Clustering）」：**
   系統不會按照動畫第 1 集、第 2 集的順序排列，而是用聲學特徵提取器（如 `SenseVoice` 與音高分析）把所有片段打散重排，依**語氣情緒（平靜、激動、低語）**與**音質純淨度**分成不同資料桶，讓模型能系統性地學習該角色的不同面貌。
3. **重複台詞去重與發音平衡（Deduplication & Balancing）：**
   如果某個配角在 20 集裡講了 30 次「遵命，大人！」，全放進去會導致模型過度擬合這幾個字。演算法會透過自動語音辨識（ASR）比對文本，把重複度過高的口頭禪剔除，只保留發音最清晰的一兩條，確保訓練材料的**音素覆蓋率（Phoneme Coverage）**均衡。

---

### 二、 如何把「大雜燴」加工成「真正的訓練材料」？

除了重組順序，前處理管線還會對這批散落各集、環境不一的音檔執行四道「錄音室化」加工：

| 原始大雜燴的常見問題 | 自動化加工技術 | 加工後的訓練材料效果 |
| :--- | :--- | :--- |
| **場景不一**（山洞有回音、室外有風聲、室內有悶響） | **去混響（De-reverb）＋ 頻譜均衡對齊（EQ Matching）** | 消除空間殘響差異，讓散落各集的片段聽起來像**同一天在同一個錄音室**錄製的。 |
| **音量忽大忽小**（遠景低語 vs. 近景大喊） | **響度標準化（`-23 LUFS` Loudness Normalization）** | 統一整體聲壓基準，避免模型訓練時梯度震盪，同時完整保留語調的情感起伏。 |
| **高頻細節被背景音效或壓縮破壞** | **語音頻寬修復（Apollo / ClearerVoice SR）** | 自動補全 16kHz～48kHz 的齒音與氣音細節，消除傳統分離工具常見的「水波聲／電音感」。 |
| **總素材量偏少、語氣變化不夠多** | **保音高微幅變速增強（Speed Perturbation `0.95x / 1.05x`）** | 在不改變角色聲帶音色的前提下，安全地將核心乾淨切片擴增 2～3 倍，提升模型泛化能力。 |

---

### 三、 訓練階段的「課程學習（Curriculum Learning）」排程

當材料加工完成後，訓練腳本甚至會刻意控制**餵給模型的先後順序**：
* **第一階段（鎖定核心音色）：** 優先餵入音質評分（`UTMOS`）最高、背景最純淨的平穩台詞，讓模型快速且精準地抓住該配角的聲帶共鳴與音色本質。
* **第二階段（擴展語氣張力）：** 接著才混入語速較快、音高起伏較大的激動台詞，微調模型的韻律預測能力，確保角色在「能說任何新台詞」的同時，音色依然穩固不走樣。

## User:

> 12/10/2026 17:18:01

好的 現在我要詳細了解 虛擬ai聊天夥伴是如何 弄出來的 我想了解詳細的完整過程 以及使用的模型技術方法等 我設想的情況是這樣 包含2d 3d角色 然後最後的樣子應該是畫面會有該角色的背景 就跟我們視訊聊天那種風格很像 然後該動畫角色可以跟你聊天對談 他有自己的個性風格等 依照這樣以及你的談話來回應跟你聊天 那聲音的部分應該是跟之前說的一樣把 也是用相關技術 然後用訓練出來的音色說話 但我好奇的是 為了要有點氣氛 因此該角色 應該會要有適當的反應 包含不同的臉部表情動作  以及適當的肢體動作等 那我想了解 這樣的呈現是如何辦到的 以及如果是2d跟3d他們的差異 不考慮真實 全部都是動畫相關

## Gemini:

> 12/10/2026 17:18:01 · 4 Hydrogen High

> **Thinking steps**
>
> **Designed system architecture**
>
> Constructed a comprehensive architectural framework for building a real-time interactive virtual chat companion using low-latency audio pipelines, websocket streaming layers, and memory persistence databases to ensure seamless user conversations.
>
> **Structured technical workflow**
>
> Outlined the complete engineering pipeline for creating a real-time anime virtual chat companion, detailing the integration of low-latency voice models, live-stream audio layers, and dual pathways for 2D Live2D meshes versus 3D stylized character rigging.
>
> **Organized character animation pipelines**
>
> Evaluated the technical workflows required to drive real-time anime companion avatars, detailing the distinct architectural differences between 2D mesh binding and 3D skeleton rigging for virtual video call interactions.
>
> **Detailed video rendering and motion mechanics**
>
> Evaluated camera compositing techniques with depth of field and handheld noise alongside a three-layer motion blending architecture to drive procedural idle micro-movements, audio-driven lip sync, and semantic expression triggers for interactive avatars.
>
> **Examined software interface**
>
> Evaluated the provided software screenshot depicting a mesh polygon editor dialogue to understand the specific manual tool functionality shown.
>
> **Evaluated character animation architectures**
>
> Examined real-time audio-driven pipelines and expression driving mechanisms to compare procedural facial rigging against generative gesture synthesis for anime characters.
>
> **Compared 2D and 3D character pipelines**
>
> Analyzed the technical requirements for live video call style rendering, contrasting procedural physics layers and audio driven lip sync mechanisms between Live2D Cubism and three dimensional frameworks.

要打造一個具備「視訊通話沉浸感」、能聽懂語氣、用專屬音色即時對談，且擁有豐富臉部表情與肢體反應的動畫 AI 虛擬夥伴，本質上是一套**「低延遲全雙工串流多模態管線（Full-Duplex Multimodal Streaming Pipeline）」**。

整套系統並不是靠單一模型硬撐，而是將「聽覺、大腦導演、語音合成、角色動作驅動、視訊場景渲染」五個模組透過 WebSocket 或 WebRTC 串流接在一起，把端到端反應延遲壓在 **0.8～1.5 秒內**，才能營造出真人在跟你視訊聊天的即時互動感。

---

### 一、 完整運作流程：從「聽到你說話」到「做出反應開口回應」

當你對著麥克風講出一句話時，背後會依序觸發以下五個階段的串流處理：

#### 1. 聽覺與即時插話打斷（VAD ＋ 情緒語音辨識 ASR）
* **語音活動偵測（Silero VAD / TEN VAD）：** 持續監聽麥克風，一旦偵測到你開口，若 AI 正在講話會立刻觸發 **Barge-in（插話打斷機制）**，瞬間中斷語音播放並清空音訊緩衝區，模擬真人對話中「被插話時停下來聽你說」的自然反應。
* **帶情緒的語音轉文字（SenseVoice-Small / Qwen3-ASR）：** 將你的語音轉成文字。使用 `SenseVoice` 的關鍵優勢在於它除了轉錄文字，還會同步輸出你的**語氣情緒標籤**（例如偵測出你語氣疲憊、開心或生氣），讓角色能「聽出你的心情」再決定怎麼安慰或吐槽你。

#### 2. 大腦、雙層記憶與「動作導演」（LLM ＋ 行為標籤解析）
* **人格與記憶檢索：** 本地大語言模型（如 `Qwen3` 或 `Gemma` 系列）載入角色人設（System Prompt），並搭配**雙層記憶架構**——短期視窗記住當下對話脈絡，向量資料庫（RAG）則長期儲存你們過去聊過的喜好、約定與日常事件。
* **邊說話邊下「演戲指令」（Inline Control Tags）：** 這是讓角色「活起來」的核心技巧。透過提示詞規範，讓 LLM 在生成台詞的同時，在句首或句中插入結構化標籤，例如：
  > `[emotion:shy][gesture:look_away] 才、才不是特地等你上線的呢！[emotion:smile][gesture:nod] 不過既然來了，就陪你聊一下吧。`
* **串流標籤攔截器（Stream Parser）：** 後端程式會在 LLM 逐字吐出內容時即時過濾掉 `[...]` 標籤——**純文字送去語音合成，控制標籤則透過 WebSocket 立刻送給前端的角色驅動引擎**，讓角色在開口前 0.1 秒就先做出害羞別過頭的動作。

#### 3. 句級串流語音合成（Sentence-Level Streaming TTS）
* 為了不讓角色等整段話算完才開口，系統會以標點符號（`，。！？`）為單位切分句子，每湊滿一句就立刻送入你訓練好的本地角色音色模型（如 **CosyVoice 3**、**GPT-SoVITS** 或 **Qwen3-TTS**；若追求極致聲線還原，可在後方串接低延遲 **RVC** 管線）。
* 音訊生成的同時，音訊引擎會即時提取每一幀的**音量振幅（RMS）**與**音素（Phoneme / Viseme）特徵**，同步串流給渲染端驅動嘴型。

#### 4. 視訊通話感場景合成（Video-Call Compositing）
要讓畫面看起來像「正在開視訊」而不是生硬的去背貼圖，渲染引擎會組合四個視覺層次：
1. **視訊鏡頭構圖（Bust-Up Framing）：** 將攝影機焦距設在等效 `35mm–50mm`，取景框鎖定在角色胸口以上的半身特寫。
2. **動態生活背景（Dynamic Room Environment）：** 放入符合角色人設的房間場景（書桌、書架、窗戶），背景加入隨現實時間變化的日夜光影、窗外飄動的樹影或室內微塵粒子。
3. **景深虛化（Depth of Field）：** 對背景施加輕微高斯模糊，將視覺焦點鎖死在角色臉部。
4. **手持鏡頭微晃（Procedural Camera Noise）：** 加入極微幅的柏林雜訊（Perlin Noise）鏡頭呼吸感晃動，並在角色開心湊近或驚訝後仰時微調鏡頭焦距。

---

### 二、 角色如何做出「自然表情」與「豐富肢體動作」？

如果只靠 LLM 發出 `[happy]` 指令才動一下，角色在沒說話時會像雕像一樣僵硬。成熟的虛擬夥伴系統採用**「三層動作混合架構（3-Layer Motion Blending）」**，讓三個層級的動畫同時疊加運作：

| 動作層級 | 驅動來源 | 負責呈現的細節 | 技術實現方式 |
| :--- | :--- | :--- | :--- |
| **第一層：底層生理微動**<br>（Idle & Physics） | 引擎每幀自動計算<br>（無需 AI 介入） | 胸口呼吸起伏、隨機自然眨眼、眼神追蹤鏡頭、頭髮與衣領物理飄動 | 正弦波呼吸曲線、隨機眨眼計時器、眼球 LookAt 目標點、Spring Bone 彈簧骨骼物理 |
| **第二層：中層音訊連動**<br>（Audio-Driven） | TTS 即時輸出的語音波形與頻譜 | `A / I / U / E / O` 五大母音精準對嘴、隨重音挑眉、講話時頭部自然輕微點動 | 音訊共振峰分析（`uLipSync`）或神經網路音訊轉表情（`Audio2Face` / `LivePortrait`） |
| **第三層：高層語意與肢體**<br>（Semantic & Gesture） | LLM 情緒標籤 ＋ 生成式動作模型 | 開心眯眼、嘟嘴臉紅、生氣皺眉、揮手打招呼、歪頭思考、雙手抱胸、攤手 | Blendshape 權重平滑插值（Damping）、預設動畫狀態機切換、或 **Audio-to-Gesture 模型**即時生成手勢 |

> **進階自然肢體技巧（Audio-to-Gesture）：** 在 3D 角色上，除了預設動作庫，還可以串接開源語音驅動肢體模型（如 **EMAGE** 或 **DiffuseStyleGesture**）。它會直接讀取 TTS 生成的語音節奏與重音頓點，即時計算出上半身與雙手的自然擺動軌跡，讓角色每次講話的手勢都不會重複。

---

### 三、 2D 動畫角色 vs. 3D 動畫角色：技術路線與呈現差異

在純動畫風格的前提下，2D 與 3D 路線在模型製作、動作自由度與畫面表現上有截然不同的架構邏輯：

#### 1. 2D 動畫角色路線（Live2D Cubism / Inochi2D）
* **角色製作與綁定方式：**
  需要一張高解析度的角色立繪 PSD 檔，將**左眼睫毛、瞳孔、高光、眉毛、前髮、側髮、後髮、頭部、領口、左右手臂**拆分成數十到上百個獨立圖層。接著匯入 **Live2D Cubism**（或完全開源的 **Inochi2D**）建立 2D 網格（Mesh），綁定變形器（Deformer）與物理擺動參數。
* **表情與動作如何驅動：**
  本質上是「2.5D 偽立體視差變形」。透過調整參數（如 `ParamAngleX/Y` 轉頭、`ParamEyeLOpen` 眨眼、`ParamMouthForm` 嘴角弧度）讓平面圖層產生立體錯覺。
  * **表情極具日系動畫魅力：** 可以輕鬆做出 3D 難以還原的**手繪賽璐珞線條、眼眶微光閃爍、臉頰紅暈貼圖漸顯，甚至掛上 Q 版「生氣青筋、冒冷汗、驚嘆號」等二次元符號**。
  * **動作物理限制：** 轉頭角度通常受限於 **$\pm 30^\circ$ 以內**（無法轉身背對鏡頭）；若要做「雙手比 YA、托腮、抱抱枕」等大幅度肢體動作，必須在立繪階段就預先畫好對應的手臂差分圖層，透過參數開關切換（Keyform Toggle）。
* **代表性開源整合框架：** **Open-LLM-VTuber**、**airi**（內建 WebGL Live2D 渲染器）。

#### 2. 3D 動畫角色路線（VRM / Blender 三渲二 ＋ Unity / Godot / WebGL）
* **角色製作與綁定方式：**
  擁有完整的三維網格模型（可使用 **VRoid Studio** 快速捏臉生成 `.vrm` 格式，或用 **Blender** 自建模型搭配 `MToon` / `LilToon` 三渲二賽璐珞著色器渲染）。模型內建標準人形骨架（Humanoid Rig）、**52 個 ARKit 面部混合變形（Blendshapes）**，以及頭髮、呆毛與裙擺的骨骼物理（Spring Bones）。
* **表情與動作如何驅動：**
  * **全空間 $360^\circ$ 自由度：** 角色可以在 3D 房間裡自由轉身、從椅子上站起來、湊近視訊鏡頭盯著你看，甚至拿取桌上的咖啡杯或書本互動。
  * **海量動作資源與 AI 生成動作：** 可直接套用任何標準人形 3D 動作捕捉（MoCap）檔案（`.fbx` / `.vrma`），或串接即時 **Audio-to-Gesture** 模型生成連續手勢；若發現某個動作不夠自然，在 Blender 調整骨架關鍵幀就能無限擴充動作庫。
  * **真實環境光影融合：** 3D 角色與 3D 房間背景處於同一個光照空間，窗外的夕陽餘暉或電腦螢幕的冷光會真實打在角色的臉頰與髮絲邊緣（Rim Light），視訊通話的臨場感最強。
* **代表性開源整合框架：** **Amica**、**airi**（同步支援 VRM）、**ChatVRM**，或使用 **Unity / Godot** 搭配 `UniVRM` 自建專屬客戶端。

---

### 四、 2D 與 3D 方案綜合對照表

| 比較維度 | 2D 動畫角色（Live2D / Inochi2D） | 3D 動畫角色（VRM / Blender 三渲二） |
| :--- | :--- | :--- |
| **賽璐珞畫風還原度** | **極高（100% 原汁原味手繪質感）** | **中高**（依賴三渲二著色器與法線編輯調校） |
| **表情與二次元符號** | 極豐富（支援臉紅、眼淚、手繪符號差分） | 支援 52 組標準臉部肌肉變形，情緒細膩但較少 Q 版符號 |
| **肢體動作自由度** | **受限**（$\pm 30^\circ$ 轉頭，大動作需預繪差分圖層） | **極高**（$360^\circ$ 空間移動、可套用無限動作庫與物理互動） |
| **視訊房間光影融合** | 較弱（角色與背景分層，光影需靠濾鏡微調） | **極強**（角色與房間共享即時光源、陰影與景深） |
| **本地端算力消耗** | **極低**（幾乎不佔用 GPU VRAM，省下顯存給 LLM 與 TTS） | **中等**（高畫質三渲二＋即時物理約佔 1.5～3GB VRAM） |
| **自製角色門檻** | 需具備 2D 拆件繪圖與 Live2D 網格綁定經驗 | 可用 VRoid 快速產出，或透過 AI 3D 生成＋自動綁骨管線製作 |

---

### 五、 本地端自建推薦架構（兼顧低延遲與可擴充性）

如果你想在本地端打造一套可同時切換 **2D 與 3D 角色**、且能直接掛載你訓練的音色模型的系統，最乾淨的架構是採用**「前後端分離的微服務架構」**：

1. **後端 AI 中樞（Python FastAPI ＋ WebSocket）：**
   * 負責統一管理音訊串流與 AI 推論：`Silero VAD` $\rightarrow$ `SenseVoice-Small` $\rightarrow$ 本地 `LLM`（輸出台詞＋情緒動作標籤） $\rightarrow$ 句級串流 `CosyVoice 3 / GPT-SoVITS / RVC`。
   * 透過 WebSocket 同時向前端推送兩條資料流：**音訊二進位串流（PCM/Opus）**與 **JSON 動作指令流**（包含情緒標籤、動作觸發事件、即時音素權重）。
2. **前端視訊渲染端（依需求二選一）：**
   * **輕量跨平台路線（WebGL / Three.js）：** 參考開源專案 **airi** 或 **Open-LLM-VTuber** 的架構，在瀏覽器端同時支援載入 `.model3.json`（Live2D）與 `.vrm`（3D）模型，直接渲染房間背景與鏡頭特效。
   * **高畫質表現力路線（Godot 4 或 Unity）：** 若你希望 3D 房間有電影級三渲二光影、複雜道具互動與流暢的動作混合樹（AnimationTree），用遊戲引擎作為前端接收 WebSocket 指令，並透過虛擬攝影機（Virtual Camera）輸出畫面，會是視覺表現的天花板。

## User:

> 12/10/2026 17:26:55

好的 接下來我要了解針對聲音在唱歌的部分 如果說訓練訓練完一個角色音色 我們通常要怎樣讓它完整唱歌 還有作為一般像我這種不懂樂理的人  我其實會希望能有個完整的詞以及曲 然後讓該角色唱歌 那通常現在針對作詞作曲的部分 主要有哪一些相關技術以及相關的模型 那我很好奇 怎樣可以在沒有真的很懂音樂的狀態下 能弄出自己可能會喜歡的歌詞 以及相關節奏旋律等 這通常是如何辦到 以及我最好奇的 角色又要如何完整唱歌 而且音色以及key都能對上。最後另外一個普遍的情境 現在很多把原曲 然後換成讓ai cover的情況 歌詞歌曲完全不變只是聲音換成了那個角色 這又是利用哪一些方法技術模型辦到的 而且我想大多數人都會有這個疑惑 就是要怎樣確保角色真的能完全對上來唱歌 而不是聽起來還是只是一般講話然後弄得五音不全

## Gemini:

> 12/10/2026 17:26:55 · 4 Hydrogen High

> **Thinking steps**
>
> **Investigated beginner music creation**
>
> Evaluated generative audio tools and vocal synthesis software to determine accessible entry points for individuals without formal music theory training or background.
>
> **Synthesized core technical facts**
>
> Combined recent search findings to outline the primary technical realities and ensure the explanation addresses the core information accurately and completely.
>
> **Mapped AI singing workflows**
>
> Outlined a two-stage open-source workflow separating melody composition using music models from voice conversion using pitch extraction tools to make spoken dialogue models sing on-key.
>
> **Extracted dry lead vocals**
>
> Separated lead vocals from background instrumentation and harmonies while removing studio reverberation to prepare clean isolated audio for voice conversion.
>
> **Optimized voice conversion parameters**
>
> Established precise index rate thresholds and pitch transposition semitone adjustments to bridge vocal range gaps between male and female tracks while detailing fundamental frequency pitch contour extraction mechanics.

**完全做得到，而且就算完全不懂樂理、五線譜或編曲，現在透過開源模型管線也能讓你的角色唱出音準精準、富有情感的原創歌曲與翻唱（AI Cover）。** [diffrhythm](https://diffrhythm.com/#:~:text=From%20simple%20melodies%20to%20complex%20symphonies%2C%20let,a%20single%20process.%20*%20Full%2DLength%20Song%20Creation.)

這裡要先釐清一個最核心的技術觀念：**單純用來「講話」的語音克隆模型（如 GPT-SoVITS、CosyVoice），不能直接拿來唱歌**——如果你直接把歌詞丟進講話模型，它只會像「朗誦詩詞或唸經」一樣平淡且完全沒有音準。 [GitHub](https://github.com/ace-step/ACE-Step-1.5/issues/776#:~:text=Works%20best%20with%20musical%20content.%20What's%20NOT,So%2DVITS%2DSVC.%20*%20Other%20dedicated%20voice%20cloning%20models.)

要讓角色完整唱歌，業界與開源社群的標準做法是採用**「兩段式接力管線（詞曲原唱生成 $\rightarrow$ 歌聲音色轉換 SVC）」**：先讓開源音樂大模型負責作詞、作曲、編曲並唱出一段音準完美的「標準導唱（Guide Vocal）」，再用**歌聲轉換模型（RVC / Seed-VC）**把導唱的音色替換成你的角色。 [arXiv](https://arxiv.org/html/2612.10275v1)

---

### 一、 不懂樂理如何「作詞、作曲、編曲」？

現在的開源音樂模型已經將「詞、曲、編曲、人聲演唱」整合成端到端生成，你只需要用自然語言描述感覺即可： [arXiv](https://arxiv.org/html/2602.00744v1#:~:text=5%20establishes%20a%20unified%20framework%20for%20complex,diverse%2C%20long%2Dtail%20demands%20of%20modern%20music%20production.)

#### 1. AI 自動作詞與段落規劃（本地 LLM）
你不需要懂押韻格律或曲式結構，只要告訴本地語言模型（如 `Qwen3` 或 `Gemma`）你想表達的故事、角色性格或動漫氛圍，並要求它加上**結構標籤（Metatags）**即可。這類標籤能直接指揮後方的音樂模型何時該進副歌、何時該情緒爆發：
* `[Verse]`（主歌：敘事鋪陳、語氣較平穩）
* `[Pre-Chorus]`（導歌：情緒漸強、準備推進）
* `[Chorus]`（副歌：旋律最高潮、記憶點最強）
* `[Bridge]`（橋段：轉折或獨白感）
* `[Outro]`（尾奏：漸弱收尾）

#### 2. 開源「詞曲＋編曲＋人聲」一體化生成模型 [diffrhythm](https://diffrhythm.com/#:~:text=From%20simple%20melodies%20to%20complex%20symphonies%2C%20let,a%20single%20process.%20*%20Full%2DLength%20Song%20Creation.)
將寫好的帶標籤歌詞，搭配一段風格提示詞（例如：`upbeat anime J-pop opening, 175 BPM, energetic electric guitar, bright synth, female vocal`），丟入以下開源模型，幾十秒內就能生成一首完整立體聲歌曲： [diffrhythm](https://diffrhythm.com/#:~:text=*%20Blazingly%20Fast%20Performance.%20Create%20complete%20songs,prompt%20during%20inference.%20*%20Diverse%20Musical%20Styles.)

* **ACE-Step 1.5（目前綜合能力最強的開源音樂模型）：** 採 MIT 開源授權，採用「語言模型規劃師 ＋ 擴散聲學渲染器（DiT）」雙架構。 [Song Creator Pro](https://songcreator.pro/blog/best-open-source-ai-music-models#:~:text=Crediting%20YuE2%20is%20encouraged%20but%20optional.%20Vocals,YuE2%20release.%20YuE2%20in%20Song%20Creator%20Pro.) 即使你完全不懂 BPM（速度）或調性（Key），它內建的規劃器會自動幫你把模糊的風格描述翻譯成專業音樂藍圖，生成最長 10 分鐘、支援超過 50 種語言（含中、日、英）的完整歌曲。它還支援**局部重繪（Repaint）**——如果整首歌都很好聽，只有副歌旋律不喜歡，可以只框選副歌重新生成。 [arXiv](https://arxiv.org/html/2602.00744v1#:~:text=Instead%20of%20an%20end%2Dto%2Dend%20black%20box%2C%20we,to%20relieve%20the%20DiT%20of%20semantic%20ambiguities.)
* **YuE2：** 在人聲歌唱的真實感與樂曲情感張力上表現極佳（最長支援 6 分鐘），特別擅長中文與英文流行抒情曲風，生成的導唱極具專業歌手水準。
* **DiffRhythm 2：** 採用非自回歸潛空間擴散技術，生成一首 4 分多鐘完整歌曲只需約 **10 秒鐘**，非常適合拿來「快速抽卡」，短時間內大量試聽不同旋律直到挑出你最喜歡的版本。 [diffrhythm](https://diffrhythm.com/#:~:text=DiffRhythm%20can%20synthesize%20complete%20songs%20with%20both,efficient%20design.%20*%20Simple%20and%20Elegant%20Design.)

---

### 二、 如何讓訓練好的角色「完整唱出這首原創歌」？

當你用上述模型生成出一首喜歡的歌後，這首歌裡的人聲是模型內建的「通用歌手音色」。接下來只要透過四個步驟，就能無損換成你的角色聲音：

1. **人聲與伴奏剝離（Stem Separation）：**
   直接使用 **ACE-Step 1.5 內建的 `Extract`（人聲提取）模式**，或是用 **UVR5（載入 `BS-Roformer` 模型）**，將剛剛生成的歌曲拆成兩條乾淨音軌：`純人聲導唱（Vocals.wav）` 與 `純伴奏（Instrumental.wav）`。 [GitHub](https://github.com/AI-Singing-Voice-Conversion/SVC#:~:text=Reduce%20tone%20leakage%20by%20replacing%20the%20source,model%20to%20quickly%20separate%20vocals%20and%20instruments.)
2. **載入角色音色模型（RVC v2 或 Seed-VC）：** [arXiv](https://arxiv.org/html/2612.10275v1)
   * **微調路線（RVC v2）：** 即使你之前收集的素材只有角色「講話」的 3～10 分鐘乾淨切片，RVC 依然能精準學會該角色的聲帶共鳴與音色特質。 [Hugging Face](https://huggingface.co/blog/Dzkaka/diffrhythm-open-source-ai-music-generator#:~:text=*%20Professional%20Quality%20Output.%20Despite%20its%20simplicity%2C,contributions%20is%20its%20commitment%20to%20open%20science.)
   * **零樣本路線（Seed-VC）：** 如果連訓練都想省下來，開源的 **Seed-VC** 支援「零樣本歌聲轉換」，只要提供一條 5～10 秒的角色乾淨語音，就能直接進行歌聲轉換。 [arXiv](https://arxiv.org/html/2612.10275v1)
3. **執行歌聲轉換與「八度升降 Key」：**
   將 `Vocals.wav` 送入 RVC（音高提取器務必選 **`RMVPE`**），轉換成你的角色音色。
   * **如果原唱與角色音域不同怎麼辦？** 假設 AI 生成的導唱是低沉男聲，而你的角色是高音少女，只要把 RVC 的 **Transpose（移調／升降 Key）設為 `+12`（剛好升一個八度）**；反之男聲唱女歌則設為 `-12`（降一個八度）。因為差 12 個半音在樂理上是完全相同的音名，**所有音符都會 100% 貼合原本的伴奏和弦，絕對不會走音**，同時又能讓角色用最自然舒適的音域演唱。
4. **音軌混音輸出：**
   用 FFmpeg 或混音工具把轉換後的「角色歌聲」加上一點空間殘響（Reverb），與原本的 `Instrumental.wav` 合併，就完成了一首專屬角色原創單曲。 [AI Grants India](https://aigrants.in/topics/open-source-ai-voice-conversion-tools#:~:text=Pin%20Python%2C%20PyTorch%2C%20CUDA%2C%20FFmpeg%2C%20and%20model,checkpoint%20on%20short%20clips%20before%20attempting%20training.)

---

### 三、 現成歌曲「AI 翻唱（AI Cover）」是如何辦到的？

網路上常見「某角色翻唱周杰倫、動漫 OP 或流行歌」，詞曲伴奏完全不變、只換人聲，技術原理與上面完全相同，但在「前處理去雜質」上多了一道關鍵工序： [arXiv](https://arxiv.org/html/2602.00744v1#:~:text=5%20establishes%20a%20unified%20framework%20for%20complex,diverse%2C%20long%2Dtail%20demands%20of%20modern%20music%20production.)

1. **三階段精準剝離（把和聲與殘響洗乾淨）：**
   商用歌曲的音軌混有大量合音與錄音室回音，若直接丟進 RVC 轉換，模型會因為同時聽到兩個重疊音高而產生嚴重破音與電音感。因此標準流程會依序過三道模型：
   * `BS-Roformer`：分離出「所有歌聲」與「純伴奏」。
   * `Mel-Band Roformer Karaoke`（或 `UVR-BVE`）：剝離背景合音（Backing Vocals），只留下單一聲線的**主唱人聲**。 [GitHub](https://github.com/AI-Singing-Voice-Conversion/SVC#:~:text=Reduce%20tone%20leakage%20by%20replacing%20the%20source,model%20to%20quickly%20separate%20vocals%20and%20instruments.)
   * `UVR-DeEcho-DeReverb`：消除原曲的空間回音，還原成完全乾燥的**純淨乾聲（Dry Vocal）**。
2. **RVC / Seed-VC 音色替換：**
   將乾燥的主唱人聲送入角色模型轉換。參數上通常會將 `Index Rate（特徵檢索率）` 設在 **`0.5～0.75`** 之間——既能鎖住角色獨特的音色，又能保留原唱清晰的咬字發音。
3. **跨性別／跨音域微調（若差八度仍太高或太低）：**
   若原曲 key 對你的角色來說太高，除了在 RVC 調整 `+12 / -12` 之外，也可以先用音訊工具（如 `Rubber Band`）將「純伴奏」與「乾聲」同步升降 `2～4` 個半音（保持速度不變），轉完音色再混音，就能避免角色唱高音時出現撕裂尖叫聲。
4. **補回殘響與和聲混音：**
   幫轉換好的角色主唱加上與原曲空間感相近的殘響，再將原本剝離出來的伴奏與背景合音混音回去，整首歌聽起來就會像角色親自進錄音室唱的一樣。

---

### 四、 核心揭秘：為什麼 AI 唱歌能「完全對上音準、不像唸經、不五音不全」？

很多人好奇，為什麼用講話訓練出來的角色模型，唱歌時卻能精準踩在每個節拍上、甚至還會抖音和轉音？這背後的關鍵在於**歌聲轉換（SVC）與文字轉語音（TTS）完全不同的底層物理架構**： [arXiv](https://arxiv.org/html/2602.00744v1#:~:text=5%20establishes%20a%20unified%20framework%20for%20complex,diverse%2C%20long%2Dtail%20demands%20of%20modern%20music%20production.)

| 比較項目 | 文字轉語音（TTS，如 GPT-SoVITS） | 歌聲轉換（SVC，如 RVC / Seed-VC） |
| :--- | :--- | :--- |
| **音高（音準）來源** | 模型看文字「自己猜」語調高低 | **從原唱音軌直接提取精確物理頻率（Hz）** |
| **節奏與字長控制** | 靠注意力機制預測每個字唸多久 | **100% 鎖定原唱時間軸，逐幀對齊** |
| **歌唱技巧表現** | 容易變成平淡朗誦，缺乏長音延展 | **完整繼承原唱的抖音、滑音、轉音與換氣聲** |

具體來說，是四項核心機制保證了角色唱歌絕不走音： [arXiv](https://arxiv.org/html/2602.00744v1#:~:text=5%20establishes%20a%20unified%20framework%20for%20complex,diverse%2C%20long%2Dtail%20demands%20of%20modern%20music%20production.)

1. **基頻軌跡硬鎖定（$F_0$ Pitch Conditioning — RMVPE）：**
   RVC 與 Seed-VC 在運作時，會先用神經網路音高追蹤器（**RMVPE**）以 **每 10 毫秒（100Hz）** 的極高頻率，掃描原唱人聲的基頻曲線（例如這 0.5 秒是 440Hz 的 La，下一秒滑到 523.25Hz 的 Do）。解碼器在生成聲音時，被數學結構強制限制在這些精確頻率上發聲——**只要原唱或 AI 導唱本身沒走音，你的角色在物理上就不可能唱出五音不全的音高**。
2. **語義內容與音色徹底解耦（ContentVec / HuBERT）：**
   系統會透過 `ContentVec` 編碼器把原唱拆解成「純粹的發音動作（嘴型開合、母音子音切換）」，完全剝除原唱者的身份特徵；再由角色模型把「角色的聲帶共鳴與鼻腔共振（Timbre）」套上去。 [GitHub](https://github.com/AI-Singing-Voice-Conversion/SVC#:~:text=Reduce%20tone%20leakage%20by%20replacing%20the%20source,model%20to%20quickly%20separate%20vocals%20and%20instruments.)
3. **微韻律與演唱技巧無損遷移：**
   因為音量包絡線（Amplitude Envelope）與 $F_0$ 曲線都是逐幀提取的，原唱者在尾音處的**自然微顫音（Vibrato）、真假音轉換的氣音（Falsetto）、情緒激動時的喉音顆粒感**，都會原封不動地轉移到你的角色聲線上。
4. **特徵檢索補強（FAISS Index Retrieval）防止「講話腔」：**
   如果角色原本只用「講話素材」訓練，遇到拉長音的高音時，模型有時會不知道該怎麼共鳴而顯得單薄。RVC 透過預先建立的聲學特徵索引庫（`.index`），在每一幀生成時自動檢索角色訓練集中最接近的母音共振特徵進行融合，讓拉長音依然飽滿且具備該角色的聲線辨識度。

---

### 五、 完整工作流總覽

```text
[不懂樂理的你] ──► 本地 LLM (自動寫出帶 [Verse]/[Chorus] 標籤的歌詞)
                       │
                       ▼
              ACE-Step 1.5 / YuE2 (自動作曲、編曲，生成「完整歌曲＋標準導唱」)
                       │
                       ▼
              UVR5 (BS-Roformer + 去合音 + 去殘響) ──► 拆出「純伴奏」與「乾淨導唱乾聲」
                                                                 │
                                                                 ▼
                                                RVC v2 (RMVPE 鎖定音高 + ±12 移調)
                                                   ▲
                                                   │ (載入你用講話切片訓練的角色音色)
                                                   ▼
                                          角色完美演唱乾聲 ──► 加殘響 ＋ 與純伴奏混音 ──► 最終歌曲
```

## Sources
- [DiffRhythm - AI Music Generator](https://diffrhythm.com/#:~:text=From%20simple%20melodies%20to%20complex%20symphonies%2C%20let,a%20single%20process.%20*%20Full%2DLength%20Song%20Creation.) (diffrhythm)
- [voice clone/conversion support? · Issue #776 - ACE-Step-1.5 - GitHub](https://github.com/ace-step/ACE-Step-1.5/issues/776#:~:text=Works%20best%20with%20musical%20content.%20What's%20NOT,So%2DVITS%2DSVC.%20*%20Other%20dedicated%20voice%20cloning%20models.) (github)
- [Zero-Shot Speech-Based Singing Voice Cloning - arXiv](https://arxiv.org/html/2612.10275v1) (arxiv)
- [ACE-Step 1.5: Pushing the Boundaries of Open-Source Music](https://arxiv.org/html/2602.00744v1#:~:text=5%20establishes%20a%20unified%20framework%20for%20complex,diverse%2C%20long%2Dtail%20demands%20of%20modern%20music%20production.) (arxiv)
- [The Best Open Source AI Music Models in 2026 (Compared)](https://songcreator.pro/blog/best-open-source-ai-music-models#:~:text=Crediting%20YuE2%20is%20encouraged%20but%20optional.%20Vocals,YuE2%20release.%20YuE2%20in%20Song%20Creator%20Pro.) (songcreator)
- [AI-Singing-Voice-Conversion/SVC - GitHub](https://github.com/AI-Singing-Voice-Conversion/SVC#:~:text=Reduce%20tone%20leakage%20by%20replacing%20the%20source,model%20to%20quickly%20separate%20vocals%20and%20instruments.) (github)
- [DiffRhythm: Revolutionizing Open Source AI Music Generator](https://huggingface.co/blog/Dzkaka/diffrhythm-open-source-ai-music-generator#:~:text=*%20Professional%20Quality%20Output.%20Despite%20its%20simplicity%2C,contributions%20is%20its%20commitment%20to%20open%20science.) (huggingface)
- [Open-Source AI Voice Conversion Tools: 2026 Guide](https://aigrants.in/topics/open-source-ai-voice-conversion-tools#:~:text=Pin%20Python%2C%20PyTorch%2C%20CUDA%2C%20FFmpeg%2C%20and%20model,checkpoint%20on%20short%20clips%20before%20attempting%20training.) (aigrants)

## User:

> 12/13/2026 14:28:05

- [image_ee00d2.jpg](https://lh3.googleusercontent.com/gg/AATV_T4l2ScPlWRMSaWndAL_sd-FnnwVgJvWb-QaIUwJLmTUXvEpu_xdGaHxJC1h1a12uzxUBissQXsK8z9p0gcyl3tEPL9uLCMdFBkIhus_0u5xjZy7fWT4HZpnVPHVNIB8XprwiCmM5OmTxmlHqrV_YrkRBQZ279bBmBXbbgKZiSBQP07QFIqj1CWhaI_b1cWYN24N8oHSjE_ctkOrlwepLnQd6w78SMArkDyqpA0_DFGhP442mVqnCIMqKaLpApTbtc7udUgZA4aZIrHYzjoDpGnWfM9qx01t-5I) (image/jpeg)

好的 以上針對我想了解的所有技術以及應用你說明了很多 包含各種的音訊 聲音 唱歌 圖像處理(分割 換臉) 影像(換角色 換臉) 以及結合全部應用而成的 線上虛擬聊天動態vtuber ai夥伴等 然後你也知道我正在進行相關的專案也就是AI Workstation以及其系列的子專案notebooks等 那一些部份很多也跟這個有個連結 特別是那個就預計是個主大腦以及各自子大腦的系統 互相完整分工任務 然後也都有各自的discord bot還有app等 因此我在想我們這個對話串討論的這一些 應該後續都能夠作為他的其他子專案建立對應的各自app discord bot等等 另外你也知道我有自己的對應discord server 而這一些bots我就是要讓他可以在這裡運作 完成很多任務 然後我在想後續可能也想做個可以完整管理我的server的bot 讓他能處理所有server的事物 建立管理各種頻道 還有所有內容等等 等於我想製作一個我的代理人而且是如同administrator身份的 另外也希望有bots可以自主聊天 我希望他們有很多種我設定的角色 然後可以各自扮演好角色 bots彼此間互相聊天 就像動畫電影的角色那樣 他們會自己一直聊 然後我也可以插入等 彼此也會互相回覆 或者還有說 我想建立一個role playing的系統遊戲bot 這個也有點像剛才所說的扮演角色聊天的bot 不過差異在於我希望他能有非常多的功能 他要能主要引導我根據我的回覆 以及他給的選項建議等 進行完整的一趟遊戲text based adventure game 不過為了豐富點 因此他需要可以作為narrator也能作為故事中相關角色的扮演等 同時也會不斷敘述 接下來的劇情 每次我也希望能結合生成對應圖像影片 來讓整體不只是text-based還有完整影像能讓我帶入整個遊戲情境裡面 或甚至將劇情直接生成為完整影片這樣敘述的同時 我也能看到劇情的樣子 也包含角色旁白對話還有聲音等等 然後一直在適當故事點給予我選項 讓我推進遊戲等 以上是我的想法 我希望你可以將這一些內容進一步分析並作更多的延伸 最後我希望你能弄成一個完整的google docs文件 google site (html網頁檔案) 作為我以上想做的所有內容以及其相關可以研究使用的模型技術等等 然後留給後續的專案notebooks作為基本的參考 OK的話就幫我完成 然後以下是關於AI Workstation 以及相關子專案的 目前說明 提供你參考

## 一、總體架構：主專案大腦（Hub）＋ 無限擴充子專案系統（Spokes）

整個系統已正式定案為 **「Hub（主大腦與底座總控）＋ Spokes（多個獨立應用與專屬 Agent App）」** 的模組化分流架構，讓硬體資源與基礎 AI 能力集中調度，上層專職應用各自獨立演進、避免單一對話上下文爆量。

### 1. 主專案大腦（Hub）：`00｜AI 工作站主大腦與底座總控`

- **總調度核心**：由 **Hermes Bot** 擔任全域主大腦（受信任層 `justin`），負責跨子專案任務路由、安全核准（W2 按鈕）、系統主動巡檢與掌握各子專案里程碑進度及品質評估；搭配關在 OS 級沙盒（`agent` + `bwrap` + `nftables`）的 **OpenClaw** 處理外部技能與不可信網頁。

- **統一底座職責**：統籌硬體與 1250W 雙卡／三卡電力護欄、中央 GPU 租約排程器（`gpu-lease`）、共用 LLM 端點（`:8080` / `:8082` / `:8083`）、統一多模態 RAG（`rag-mcp` + `LanceDB`）、全能型 Local Coding Agent 基礎工具鏈、共用模型倉儲契約（`/mnt/c/ai_models/_store` + `protected` 資產鎖定），以及跨專案總控文件（`PRINCIPLES.md`、`CURRENT_STATE.md`）。

- **回報邊界**：主專案不塞入各子專案的瑣碎開發細節；只有影響 VRAM／RAM 排程、Port 分配、共用 LLM 切換、共用 RAG 格式或重大里程碑時，才回報主大腦。

### 2. 次子專案系統（Spokes）：無限擴充的獨立 App 與子大腦

- **獨立規格**：不限於固定數量，依創作與業務需求隨時開立。每個 Spoke 都是一套獨立的大型系統，各自擁有：
1. 專屬本地專案目錄與獨立 GitHub Repo；
2. 獨立 Google Drive 頂層同步資料夾（透過集中式雙向引擎 `sync_bridge.py` + `init-gdrive-sync` 達成 **本地 `.md` ↔ Google Docs ↔ GitHub** 1:1 零分區雙向同步）；
3. 獨立 Gemini Notebook（與 Claude Project），主 Notebook 可跨專案掛載各子專案的 `CURRENT_STATE` 進行總控；
4. 專屬互動 App 與專屬 Discord Bot（作為該領域的子大腦）。

- **協作方式**：各 Spoke 之間不直接修改彼此程式碼，而是透過共用檔案契約、MCP 閘道、中央 `gpu-lease` 與統一 RAG 索引協作。

### 3. 三層執行優先順序與最新策略調整（2026-12-13 ADR-001 生效中）

原訂的最高工作總則分為三層：**第一層**由網頁版 Gemini／Claude 負責研究、架構設計與基礎指令；**第二層**由本地「全能型 Local Coding Agent」負責日常多檔開發與自動化；**第三層**由付費 Coding Agent（Claude Code／Antigravity）擔任最後防線與三振接棒（連續卡關 3 次產出 `.agent/HANDOFF.md`）。

> **2026-12-13 最新調整（ADR-001）**：在 Spoke B（3D Factory）P2-1 實戰 101 輪診斷後，發現本地 Coding Agent 在真實複雜多檔任務中暴露四項系統性瓶頸（`models.json` 漏宣告多模態圖片輸入導致盲眼除錯約 25 輪、單輪 `write` 撞破 `maxTokens` 截斷、推理預算耗盡致 `content` 空白、單輪思考過度膨脹與收尾重複測試拖尾）。因此現行決議為：**在 Spoke B（3D Factory）完工，且後續獨立開立之「本地 Coding Agent／本地模型／Hermes／OpenClaw／Discord Bot 實戰調校與能力極大化」專項子專案正式結案前，全站暫停「第二層優先交由本地 Agent 開發」之原則**；期間日常實作改由 **Antigravity**（額度恢復後搭配 **Claude Code**）擔任主力，本地端點（`:8082`）暫保留給結構化離線任務（如 Tier-2 VLM 視覺品管）與未來壓測基準。
> 
> 

---

## 二、完整專案目標總覽（以最新定案為主）

### （A）主專案底座目標（Hub）

1. **硬體與三卡算力護欄**：在 1250W 總電源預算與 64GB DDR5 RAM 內，穩定協調 Ryzen 9 9950X、R9700 32GB（專職 LLM）、RTX 5080 16GB（視覺／影音／3D），並預留未來第三張 **RTX 3090 24GB**（晶片組 PCIe 4.0 x4）的功耗與算力分工。

2. **多模態生成與 3D 基礎管線**：統一內容定址模型倉儲、保護個人 LoRA／RVC 資產，建置圖像（FLUX 3 Klein、Qwen-Image-2.1）、影片預演（LTX-2.5）、長片成片（MiniMax H3）與接近 Tripo 等級的 3D 資產與動作產線。

3. **雙層信任安全底座與雙引擎大腦（M13）**：落實受信任層與 `agent` + `bwrap` + `nftables` 沙盒隔離，由 Hermes 擔任主動巡檢與派工中樞，OpenClaw 於沙盒內承接外部生態。

4. **統一多模態 RAG 與中央 GPU 排程（M14）**：建立 `ai-inbox` 全模態入庫（文字／PDF／圖片／音訊聲紋實名化／影片關鍵幀）至嵌入式 `LanceDB` 並透過 `rag-mcp` 供大腦優先檢索；以 `gpu-lease` 協調 HIGH／INTERACTIVE／BATCH 顯存搶佔。

5. **自造工具工廠（M15）**：賦予本地大腦七步閉環能力（規格＋自動負向反例測試 → 沙盒建置 → 實測 → 靜態掃描 → Discord 核准 → 註冊上架）。

6. **全能型 Local Coding & Desktop Agent 底座（M17）**：建立 CLI + Web UI 雙介面同步、Claude Code 級 Diff 觀察台、四層桌面視覺定位、11 類專業 App Adapters、長任務自癒、五層防禦與手機 Discord 遠端派工能力。

7. **進階擴充底座**：三卡 RTX 3090 擴充（4-E）、Graphiti 時間軸記憶圖譜、M16 無審查創作模型盲評。

### （B）獨立應用子專案目標（Spokes）

| 子專案 | 定位與核心目標 | 最新狀態與規劃 |
| --- | --- | --- |
| **Spoke B：3D Factory** | **跨引擎全棧 3D 資產與遊戲開發系統**：涵蓋 Blender 資產／綁骨／材質、Web 3D（Three.js／R3F）、Godot 4.7、Unity（C#）、複雜空間幾何與物理數學、HF3U 自動化 QA，以及承接自 M17 的 **P2-4 複雜 3D 遊戲實戰與 RL-0～RL-2 真實 3D 資產自主試玩進化**。

 | **當前優先推進中**（依 ADR-001 暫由 Antigravity 主力執行）。

 |
| **專項子專案：本地 Agent 與大腦實戰調校** | **2026-12-13 ADR-001 新增**：針對本地 Coding Agent、本地模型、Hermes、OpenClaw、Discord Bot 進行系統性除錯與能力極大化調校，徹底解決盲眼除錯、`maxTokens` 截斷、推理預算耗盡與思考膨脹四大瓶頸。

 | **Spoke B 完工後立刻啟動**；結案驗收後恢復「第二層本地 Agent 優先」原則。

 |
| **Spoke A：H3 Studio** | **AI 長片自動化導演產線深度升級**：在既有確定性片場底座上，全面整合 DR-1～DR-6（Agents 自主派工、多模態 RAG 劇情與角色連續性、動畫素材影片自動分析、2.5D 場景數位孿生、局部 QC 自動重拍），並攻克單支渲染提速與降低 1.48× 重抽率。

 | 核心管線（H3-3c）已結案；待前述項目就緒後獨立開立深度開發。

 |
| **Spoke C：Elio Persona** | **Discord 雙工語音與角色 AI 生態**：正式併入原 **4-C 即時語音底座**（Discord DAVE、Silero VAD → Qwen3-ASR → R9700 LLM → 句級 Qwen3-TTS → 受保護個人 RVC 聲紋，首音 < 1.5s、打斷 < 300ms），結合角色長期記憶、社群梗圖／小遊戲與動態 GPU 切換。

 | 延後併入子專案獨立深耕，未來搭配 RTX 3090 發揮完整實力。

 |
| **其他未來 Spokes** | 依未來創作或工具需求無限擴充，一律比照「獨立 Repo／Drive／Notebook／App／Bot」規格建立。

 | 隨時可開立。

 |

---

## 三、已完成並結案之目標與實際進度（截至 2026-12-12）

目前主專案底座的絕大多數核心工程皆已 **100% 實測通過並正式結案**（最新主專案 Git HEAD：`4e50f87`，全站 `systemctl --failed` 為 0，紅線違規 0）：

| 里程碑階段 | 完成度 | 已落地之核心成果與關鍵驗收數據 |
| --- | --- | --- |
| **M1–M3 & 4-0** <br>

<br>硬體底座與統一 LLM | **100% 結案** | R9700（275W）＋ RTX 5080（300W）在 64GB RAM（8G zram + 8G swap）滿載併存零 OOM；統一端點 `:8080` 支援 `fast`、`iq3s`、`iq3s-max`、`q6`、`cydonia` 且開機 43 秒自動恢復；模型倉儲 `_store` 單一來源契約落地，個人 LoRA／RVC 唯讀保護。

 |
| **4-A & 電腦自動化 Phase 1** <br>

<br>多模態影音與安全沙盒 | **100% 結案** | ComfyUI 0.46.2（cu130）、FLUX 3 Klein、Qwen-Image-2.1、`ltx-preview`（LTX-2.5）上線；完成兩層信任隔離（`agent` + `bwrap` + `nftables`）、`kwin-mcp` 虛擬桌面（9/9）、`pw-mcp-gated`（3/3）與 0.037 秒 `agent-kill` 急停。

 |
| **4-B & M11–M12d** <br>

<br>3D 管線第一階段 | **100% 結案** | `asset3d` 與 `motion3d` 日常指令與新預設上線、五層交付分級與非商用標記落地、修正角色雙腿瑕疵（高階物理布料、斗篷、TRELLIS 64³、X-Part 與 Puppeteer 列為已知限制留待 RTX 3090）。

 |
| **H3-0 ～ H3-3c** <br>

<br>H3 核心片場穩定化 | **100% 結案** | 完成 `voice-intake`、5 道 CPU QC、電影運鏡編譯器（全域啟用 `H3_STUDIO_PROMPT_COMPILER=v3`）與 Discord 測試防外洩補丁；通過 **E2E-3 6 分 34 秒長片實拍**（95 支 Clip、CER 0.0018、3 人聲紋 0 FAIL、A/V 誤差 +0.341 ms）。

 |
| **M13** <br>

<br>雙引擎自主大腦 v0 | **100% 結案** | Hermes Agent（受信任總控、Discord 閘道、W2 按鈕核准、每日晨報與週偵察排程）＋ OpenClaw 完整隔離於 `agent` + `bwrap` 沙盒（隔離測試 33/33 通過）。

 |
| **M14** <br>

<br>統一多模態 RAG 與 GPU 排程 | **100% 結案** | 嵌入式 `LanceDB`（`float16[1024]` + 原生 FTS + Reranker-2B，`hit@5` 達 0.946）；`gpu-lease` 三級租約（~0.5 秒搶佔讓路、60 秒冷卻）；`ai-inbox` 全模態入庫（含 WhisperX + 聲紋實名化與 6TB 只增不刪鏡像）；`rag-mcp` 四工具接入 Hermes 與 H3 共用 QC 硬性關卡。

 |
| **M15** <br>

<br>自造工具工廠 | **100% 結案** | 七步閉環工廠上線（強制自動負向反例測試、沙盒隔離、靜態掃描、Discord 核准），已由本地模型實作並上線 `backup-audit v3` 與 `clip-tag`。

 |
| **三方雙向同步底座** <br>

<br>Drive ↔ Git ↔ GitHub | **100% 結案** | 建置集中式 `sync_bridge.py` + `init-gdrive-sync` + `drive-git-sync.timer`（每 2 分鐘輪詢），支援本地 `.md` 與 Google Docs 1:1 零分區雙向轉換與 GitHub 自動推送。

 |
| **M17（D1～Phase D）** <br>

<br>Local Agent 全能化底座 | **100% 結案** | **2026-12-12 正式結案（commit `4e50f87`）**：完成 `:8082/:8083` Sidecar 與 Claude Code 級紅綠行號 Diff UI、獨立 root W2 daemon（`agw2`）、`ai-orchestrate`（`iq3s` 主力／`fast` 單路／雙連敗升 `q6`）、四層桌面定位（CPU RapidOCR + RTX 5080 短命 **Holo2-4B 20/20 命中**、25 秒自動卸載歸還 VRAM）、11 類軟體 `app-adapters`（10 PASS，Unity 待 `.ulf` 授權）、`long-task` 長任務自癒、`security-layers` 五層防禦（IPI ASR 0.0%）、`remote-agent` 手機 Discord 遠端橋接；Phase D 7/7 總回歸 2.66s 全過、15 個 6TB 見證鏡像核對 OK。

 |

---

## 四、尚未完成與接下來待推進的任務清單

扣除已結案的底座工程，目前剩餘任務依最新策略排序如下：

### 1. 當前主線與緊接專項

1. **【進行中】Spoke B：3D Factory 跨引擎全棧 3D 與遊戲實戰**
- 涵蓋 Blender 資產／綁骨／材質管線、Three.js／Godot／Unity 跨引擎遊戲開發與空間物理數學實作，並承接 M17 延後的 **P2-4 複雜 3D 遊戲實戰與 RL-0～RL-2 自主試玩進化**。

- 依 2026-12-13 ADR-001，目前由 Antigravity 擔任實作主力；其中 Unity `6000.4.9f1` 需由你開啟 Unity Hub 登入啟用免費 Personal `.ulf` 授權。

2. **【下一順位】專項子專案：本地 Coding Agent／本地模型／Hermes／OpenClaw／Discord Bot 實戰調校與能力極大化**
- 待 Spoke B 完工後立即啟動，徹底根治 ADR-001 紀錄的四項本地 Agent 瓶頸，並補齊實戰壓測與工作流調校，結案後正式恢復「第二層本地 Coding Agent 優先」原則。

### 2. 中長期獨立子專案（待開立）

3. **Spoke A：H3 Production Studio 深度升級**
- 開立獨立 Repo／Drive／Notebook／專屬 Bot，先進行 MiniMax H3 單支提速（Turbo LoRA／步數／快取）與降低 1.48× 重抽率的專屬 Deep Research，再全面落地 DR-1～DR-6（UI 重構、Agents 自主派工、RAG 劇情角色連續性、影片自動分析），並一併清理既有 14 failed / 62 errors 舊測試與 E2E-3 殘留的 3 支錯嘴／環境音跳變。

4. **Spoke C：Elio Persona（併入原 4-C 即時語音系統）**
- 獨立開立並完整實作 Discord DAVE 雙工低延遲語音管線（首音 < 1.5s、打斷 < 300ms）、受保護個人 RVC 聲紋替換、角色長期記憶與社群互動。

### 3. 依硬體條件與空檔推進之底座進階項目

5. **4-E：三卡擴充（加裝 RTX 3090 24GB）與 3D 第二階段**
- 等實體 RTX 3090 到位後啟動：完成 1250W 功耗平衡驗證，解鎖高顯存 3D（X-Part 分件衣物、TRELLIS 64³、Puppeteer 綁骨、斗篷／長裙物理），讓 3090 承接 Omni Captioner、重負載 RAG 入庫或 Elio 語音常駐，並實測補強 3D 空間幾何的候選模型（如 `Qwen4 35B-A3B`、`gpt-oss-120b`）。

6. **Graphiti 時間軸記憶圖譜 ＆ M16 無審查創作模型盲評**
- 為大腦補上跨時間線的實體與事件關聯記憶；空檔時穿插進行 M16 五強無審查創作模型盲評，決定創作 Profile 是否由 `Cydonia 24B` 升級。

### 4. 待你手動核閱／可選項目與不擋進度待辦

- **M17 結案手動項目**：核閱並簽核 `coding_agent/m17/` 下各階段見證單（`witness_{d1..p25}.md`）；依 `PHONE_DISPATCH_RUNBOOK.md` 實測手機 Discord 派工與 W2 按鈕；可選以 `sudo` 執行 `enable_journald_fss_manual.sh` 啟用 Layer 5 日誌防竄改；啟用 Unity Personal `.ulf` 授權。

- **不擋進度的零星待辦**：H3 舊回歸 `episode af7a4820` 資料問題、H3 本機 `ws/patches` 既有 commit 推送時機、W2 無害白名單微調、休眠喚醒後的 GPU 監控實測。

## Gemini:

> 12/13/2026 14:28:05 · 4 Neon Medium

> **Thinking steps**
>
> **Assessed multimedia production workflows**
>
> Evaluated advanced audio generation, image segmentation, and video processing techniques to synthesize comprehensive ecosystem strategies for creative production workflows.
>
> **Integrated discord community architecture**
>
> Analyzed server integration parameters to structure automated administrative management tools, multi-character autonomous conversation ecosystems with turn-taking arbitration, and multimodal interactive role-playing adventure mechanics for community engagement.
>
> **Structured project documentation artifacts**
>
> Organized comprehensive specifications for multi-channel multimedia adventure systems, detailing generative visual pipelines and standalone web reference hubs to anchor subsequent notebook developments.
>
> **Organized project blueprint**
>
> Created a structured document titled AI Workstation 創作與多模態互動子專案藍圖 to outline multimedia generation, voice singing, virtual companion development, and Discord multi-agent ecosystems.
>
> **Drafted system integration roadmap**
>
> Established a technical framework detailing spoke expansion strategies, Discord channel topologies, and resource sharing protocols across multimedia, voice singing, and companion subsystems.
>
> **Integrated multimedia and voice pipelines**
>
> Structured technical parameters for character video generation pipelines, audio forging workflows utilizing vocal separation and normalization, and real-time virtual companion interaction architectures.
>
> **Structured discord governance and roleplay engines**
>
> Engineered moderation protocols, permission matrices, and interactive multi-agent chat topologies utilizing webhook impersonation and turn-taking arbiters for autonomous community roleplay.
>
> **Built offline HTML workstation**
>
> Generated a self-contained offline HTML file featuring a sleek dark-mode workstation aesthetic and zero external dependencies to ensure clean rendering in embedded website environments.
>
> **Formatted document link**
>
> Integrated the document URL with the required verbatim tag to ensure the file delivery is correctly recognized and presented to the user.

```python?code_reference&code_event_index=1
html_content = r'''<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AI Workstation 創作與多模態互動子專案藍圖 | Hub + Spokes</title>
  <style>
    :root {
      --bg-base: #0b0f17;
      --bg-surface: #131a26;
      --bg-card: #182132;
      --bg-card-hover: #1f2b40;
      --border: #26344d;
      --border-strong: #374c70;
      --text-main: #e6edf7;
      --text-muted: #98a9c4;
      --text-dim: #6f82a0;
      --accent-blue: #4ea1ff;
      --accent-cyan: #22d3ee;
      --accent-purple: #a78bfa;
      --accent-emerald: #34d399;
      --accent-amber: #fbbf24;
      --accent-rose: #fb7185;
      --radius: 12px;
      --shadow: 0 10px 30px rgba(0, 0, 0, 0.35);
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }

    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans TC", "PingFang TC", "Microsoft JhengHei", sans-serif;
      background: var(--bg-base);
      color: var(--text-main);
      line-height: 1.7;
      display: flex;
      min-height: 100vh;
    }

    /* Sidebar */
    .sidebar {
      width: 270px;
      background: #0e1420;
      border-right: 1px solid var(--border);
      padding: 24px 16px;
      position: sticky;
      top: 0;
      height: 100vh;
      overflow-y: auto;
      flex-shrink: 0;
    }

    .brand {
      padding: 0 8px 18px;
      border-bottom: 1px solid var(--border);
      margin-bottom: 18px;
    }

    .brand-badge {
      display: inline-block;
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--accent-cyan);
      background: rgba(34, 211, 238, 0.12);
      border: 1px solid rgba(34, 211, 238, 0.3);
      padding: 3px 8px;
      border-radius: 999px;
      margin-bottom: 8px;
    }

    .brand h1 {
      font-size: 17px;
      font-weight: 700;
      color: #fff;
      line-height: 1.35;
    }

    .brand p {
      font-size: 12px;
      color: var(--text-muted);
      margin-top: 4px;
    }

    .nav-group-title {
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--text-dim);
      padding: 12px 10px 6px;
    }

    .nav-link {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 8px 10px;
      border-radius: 8px;
      color: var(--text-muted);
      text-decoration: none;
      font-size: 13.5px;
      transition: all 0.15s ease;
      margin-bottom: 2px;
    }

    .nav-link:hover, .nav-link.active {
      background: rgba(78, 161, 255, 0.12);
      color: #fff;
    }

    .dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      flex-shrink: 0;
    }

    /* Main Content */
    .main {
      flex: 1;
      max-width: 1180px;
      margin: 0 auto;
      padding: 36px 40px 80px;
    }

    .hero {
      background: linear-gradient(135deg, rgba(78, 161, 255, 0.14), rgba(167, 139, 250, 0.12) 55%, rgba(34, 211, 238, 0.08));
      border: 1px solid var(--border-strong);
      border-radius: 16px;
      padding: 32px;
      margin-bottom: 32px;
      box-shadow: var(--shadow);
    }

    .hero-meta {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 14px;
    }

    .pill {
      font-size: 12px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: 999px;
      border: 1px solid var(--border-strong);
      background: rgba(19, 26, 38, 0.8);
      color: var(--text-main);
    }

    .pill.blue { border-color: rgba(78, 161, 255, 0.45); color: var(--accent-blue); }
    .pill.emerald { border-color: rgba(52, 211, 153, 0.45); color: var(--accent-emerald); }
    .pill.amber { border-color: rgba(251, 191, 36, 0.45); color: var(--accent-amber); }
    .pill.purple { border-color: rgba(167, 139, 250, 0.45); color: var(--accent-purple); }
    .pill.rose { border-color: rgba(251, 113, 133, 0.45); color: var(--accent-rose); }

    .hero h2 {
      font-size: 28px;
      font-weight: 800;
      color: #fff;
      margin-bottom: 10px;
      letter-spacing: -0.01em;
    }

    .hero p {
      color: var(--text-muted);
      font-size: 15px;
      max-width: 900px;
    }

    section {
      margin-bottom: 44px;
      scroll-margin-top: 24px;
    }

    .section-header {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 10px;
      border-bottom: 1px solid var(--border);
      padding-bottom: 10px;
      margin-bottom: 20px;
    }

    .section-header h3 {
      font-size: 21px;
      font-weight: 700;
      color: #fff;
    }

    .section-tag {
      font-size: 12px;
      color: var(--accent-cyan);
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }

    /* Cards & Grids */
    .grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
    .grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }

    .card {
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 20px;
      transition: border-color 0.15s ease, transform 0.15s ease;
    }

    .card:hover {
      border-color: var(--border-strong);
      transform: translateY(-2px);
    }

    .card h4 {
      font-size: 16px;
      font-weight: 700;
      color: #fff;
      margin-bottom: 8px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }

    .card p, .card li {
      font-size: 14px;
      color: var(--text-muted);
    }

    .card ul, .card ol {
      padding-left: 18px;
      margin-top: 8px;
    }

    .card li { margin-bottom: 5px; }

    .callout {
      background: rgba(251, 191, 36, 0.08);
      border-left: 4px solid var(--accent-amber);
      border-radius: 8px;
      padding: 14px 18px;
      margin: 16px 0;
      font-size: 14px;
      color: var(--text-main);
    }

    .callout.info {
      background: rgba(78, 161, 255, 0.08);
      border-left-color: var(--accent-blue);
    }

    .callout.danger {
      background: rgba(251, 113, 133, 0.08);
      border-left-color: var(--accent-rose);
    }

    /* Tabs */
    .tabs {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 18px;
    }

    .tab-btn {
      background: var(--bg-surface);
      border: 1px solid var(--border);
      color: var(--text-muted);
      padding: 8px 14px;
      border-radius: 8px;
      font-size: 13.5px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease;
    }

    .tab-btn:hover { color: #fff; border-color: var(--border-strong); }
    .tab-btn.active {
      background: rgba(78, 161, 255, 0.18);
      border-color: var(--accent-blue);
      color: #fff;
    }

    .tab-panel { display: none; }
    .tab-panel.active { display: block; animation: fadeIn 0.2s ease; }

    @keyframes fadeIn {
      from { opacity: 0; transform: translateY(4px); }
      to { opacity: 1; transform: translateY(0); }
    }

    /* Tables */
    .table-wrap {
      overflow-x: auto;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      background: var(--bg-surface);
      margin: 14px 0;
    }

    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13.5px;
      text-align: left;
    }

    th {
      background: #101827;
      color: #fff;
      font-weight: 700;
      padding: 12px 14px;
      border-bottom: 1px solid var(--border-strong);
      white-space: nowrap;
    }

    td {
      padding: 11px 14px;
      border-bottom: 1px solid var(--border);
      color: var(--text-muted);
      vertical-align: top;
    }

    tr:last-child td { border-bottom: none; }
    tr:hover td { background: rgba(255, 255, 255, 0.02); }

    code {
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 12.5px;
      background: rgba(78, 161, 255, 0.12);
      color: #93c5fd;
      padding: 2px 6px;
      border-radius: 5px;
    }

    .flow-box {
      background: #0d131f;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px 20px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 13px;
      color: #cbd5e1;
      overflow-x: auto;
      white-space: pre;
      line-height: 1.65;
      margin: 14px 0;
    }

    /* Filter bar */
    .filter-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 14px;
      align-items: center;
    }

    .search-input {
      background: var(--bg-surface);
      border: 1px solid var(--border-strong);
      color: #fff;
      padding: 8px 12px;
      border-radius: 8px;
      font-size: 13.5px;
      min-width: 240px;
      outline: none;
    }

    .search-input:focus { border-color: var(--accent-blue); }

    .gpu-toggle {
      display: inline-flex;
      background: var(--bg-surface);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 4px;
      gap: 4px;
      margin-bottom: 16px;
    }

    .gpu-toggle button {
      background: transparent;
      border: none;
      color: var(--text-muted);
      padding: 6px 14px;
      border-radius: 6px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
    }

    .gpu-toggle button.active {
      background: var(--accent-blue);
      color: #0b0f17;
    }

    footer {
      border-top: 1px solid var(--border);
      padding-top: 20px;
      margin-top: 40px;
      font-size: 12.5px;
      color: var(--text-dim);
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 10px;
    }

    @media (max-width: 960px) {
      body { flex-direction: column; }
      .sidebar { width: 100%; height: auto; position: static; border-right: none; border-bottom: 1px solid var(--border); }
      .main { padding: 24px 18px 60px; }
      .grid-2, .grid-3 { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <aside class="sidebar">
    <div class="brand">
      <div class="brand-badge">Hub + Spokes Blueprint</div>
      <h1>AI Workstation 創作與多模態互動藍圖</h1>
      <p>v1.0 • 2026-12-13 • Notebooks 參考基準</p>
    </div>

    <div class="nav-group-title">總覽與對齊</div>
    <a class="nav-link active" href="#overview"><span class="dot" style="background:var(--accent-blue)"></span>一、Hub + Spokes 與 Discord 對齊</a>

    <div class="nav-group-title">六大創作與互動系統</div>
    <a class="nav-link" href="#spoke-a"><span class="dot" style="background:var(--accent-cyan)"></span>二、動畫影音二創與換頭 (Spoke A)</a>
    <a class="nav-link" href="#spoke-d"><span class="dot" style="background:var(--accent-purple)"></span>三、角色音色與 AI 歌唱 (Spoke D)</a>
    <a class="nav-link" href="#spoke-c"><span class="dot" style="background:var(--accent-emerald)"></span>四、2D/3D 視訊虛擬夥伴 (Spoke C)</a>
    <a class="nav-link" href="#admin-agent"><span class="dot" style="background:var(--accent-rose)"></span>五、Discord 全權管理代理 (Hub)</a>
    <a class="nav-link" href="#spoke-e"><span class="dot" style="background:var(--accent-amber)"></span>六、自主多角色茶水間 (Spoke E)</a>
    <a class="nav-link" href="#spoke-f"><span class="dot" style="background:var(--accent-blue)"></span>七、多模態 RPG 冒險引擎 (Spoke F)</a>

    <div class="nav-group-title">底座資源與實作</div>
    <a class="nav-link" href="#model-matrix"><span class="dot" style="background:var(--accent-cyan)"></span>八、開源模型技術總表（可篩選）</a>
    <a class="nav-link" href="#gpu-schedule"><span class="dot" style="background:var(--accent-emerald)"></span>九、gpu-lease 雙卡／三卡排程</a>
    <a class="nav-link" href="#roadmap"><span class="dot" style="background:var(--accent-purple)"></span>十、ADR-001 路線圖與開立清單</a>
  </aside>

  <main class="main">
    <div class="hero">
      <div class="hero-meta">
        <span class="pill blue">Hub：Hermes + OpenClaw + W2 Guard</span>
        <span class="pill emerald">100% 本地開源優先</span>
        <span class="pill purple">2D / 3D 動畫導向</span>
        <span class="pill amber">對齊 2026-12-13 ADR-001</span>
      </div>
      <h2>AI Workstation 創作與多模態互動子專案藍圖</h2>
      <p>
        本頁整合動畫影音替換、散落台詞洗音與 AI 歌唱、2D/3D 視訊通話虛擬夥伴，以及 Discord 伺服器全權管理代理人、自主多角色茶水間與多模態互動式 RPG 冒險引擎之完整技術架構，作為後續開立獨立 Repo、Google Drive 雙向同步目錄與各子專案 Notebooks 的統一基準。
      </p>
    </div>

    <!-- 一、總覽 -->
    <section id="overview">
      <div class="section-header">
        <h3>一、Hub + Spokes 架構與現有 Discord Server 生態對齊</h3>
        <span class="section-tag">NeoJustin215's server ↔ AI Workstation Hub</span>
      </div>

      <div class="callout">
        <strong>現行策略對齊（2026-12-13 ADR-001）：</strong>在 <code>Spoke B（3D Factory）</code> 完工且「本地 Coding Agent／本地模型／Hermes／OpenClaw／Discord Bot 實戰調校」專項結案前，日常開發由 <strong>Antigravity / Claude Code</strong> 主導；所有新子專案皆沿用本藍圖之 <code>:8080</code> 統一 LLM、<code>gpu-lease</code> 排程、<code>LanceDB</code> RAG 與 <code>_store</code> 模型倉儲契約。
      </div>

      <div class="grid-2">
        <div class="card">
          <h4>現有 Discord Server 頻道盤點與對應掛載</h4>
          <ul>
            <li><strong>語音頻道區：</strong><code>ai-voice-chat</code>（Elio 語音夥伴）、<code>ai-story-room</code>（RPG 語音播報）、<code>ai-lounge</code>（多角色廣播劇）、<code>ai-creative-hour</code>。</li>
            <li><strong>創作展示區（ai-creations）：</strong><code>#ai-media</code>、<code>#showcase</code>、<code>#ai-prompt-lab</code>（由 Admin Agent 自動策展並入庫 LanceDB）。</li>
            <li><strong>角色扮演區（roleplay）：</strong><code>#roleplay</code>、<code>#character-creation</code>、<code>#roleplay-discussion</code>（掛載 Spoke E 茶水間與 Spoke F RPG 引擎）。</li>
            <li><strong>公告與日常區：</strong><code>#rules</code>、<code>#announcements</code>、<code>#faq</code>、<code>#daily-ai-prompt</code>（Admin Agent 自動維運與每日話題觸發）。</li>
          </ul>
        </div>

        <div class="card">
          <h4>子專案（Spokes）擴充總覽</h4>
          <ul>
            <li><strong>Hub 特權擴充：</strong>Discord Server Admin Agent（納編 Hermes ＋ <code>Workstation W2 Guard</code>）。</li>
            <li><strong>Spoke A（升級）：</strong>H3 Studio 動畫二創、角色／景物替換與局部換頭產線。</li>
            <li><strong>Spoke B（進行中）：</strong>3D Factory（提供 Blender 4.5 骨骼重定向與 3D 資產底座）。</li>
            <li><strong>Spoke C（升級）：</strong>Elio Persona 視訊通話感 2D/3D 動畫虛擬夥伴。</li>
            <li><strong>Spoke D（新增）：</strong>Audio &amp; Music Lab 角色音色鍛造與零樂理歌唱／翻唱工坊。</li>
            <li><strong>Spoke E / F（新增）：</strong>自主多角色茶水間 ＆ 多模態互動式 RPG 冒險引擎。</li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 二、Spoke A -->
    <section id="spoke-a">
      <div class="section-header">
        <h3>二、Spoke A 進階模組：2D/3D 動畫影片替換與局部換頭產線</h3>
        <span class="section-tag">MiniMax H3 Ref2VA • Wan 2.2-Animate • SAM 2 • Crop &amp; Stitch</span>
      </div>

      <div class="tabs" data-tabgroup="spokeA">
        <button class="tab-btn active" data-target="a-full">整隻角色與景物替換</button>
        <button class="tab-btn" data-target="a-head">只換臉／換整顆頭（身體零重繪）</button>
        <button class="tab-btn" data-target="a-3d">3D 工業級路線與音畫精修</button>
      </div>

      <div id="a-full" class="tab-panel active">
        <div class="grid-2">
          <div class="card">
            <h4>核心生成引擎配置</h4>
            <ul>
              <li><strong>MiniMax H3 Ref2VA（主力）：</strong>原生支援單次 9 圖 / 3 影 / 3 音（上限 12 檔）混合參考，於單一潛空間同步鎖定動作、外觀、遮擋關係與 32kHz 立體聲。</li>
              <li><strong>關鍵技巧 — 多視角設定板：</strong>前處理腳本自動將角色拼為「正面＋背面＋側面＋臉部特寫」白底設定板，徹底解決原角色轉身時新角色憑空變形的問題。</li>
              <li><strong>開源補強模型：</strong><code>Wan 2.2-Animate</code>（Replacement Mode ＋ Relighting LoRA 消除貼圖感）、<code>Wan VACE</code>（景物與道具抽換主力）、<code>MoCha</code>（無骨架端到端，專治誇張 2D 動畫）。</li>
            </ul>
          </div>
          <div class="card">
            <h4>自動化 App 五層管線</h4>
            <ol>
              <li><strong>切鏡層：</strong><code>FFmpeg + SceneDetect</code> 於轉場處自動切分，杜絕跨鏡頭追蹤崩壞。</li>
              <li><strong>拆解層：</strong><code>SAM 2 / SAM 3</code> 首幀點選生成動態遮罩；<code>UVR5</code> 預先剝離人聲與 BGM。</li>
              <li><strong>打包層：</strong>自動拼裝三視圖參考板並裁剪 2–15 秒乾淨參考音訊。</li>
              <li><strong>生成層：</strong>送入 <code>MiniMax H3 Ref2VA</code> 或 <code>Wan VACE</code> 進行條件生成。</li>
              <li><strong>精修與 QC 層：</strong><code>SeedVR2</code> 修復動畫線條銳利度，過自動 QC 才交付。</li>
            </ol>
          </div>
        </div>
      </div>

      <div id="a-head" class="tab-panel">
        <div class="callout info">
          <strong>為何不能整張圖直接丟進 H3「只換頭」？</strong> H3 為全畫幅潛空間擴散模型，整圖編解碼會造成 2D 賽璐珞線條變軟與背景紋理漂移（Texture Drift）。此外動畫角色 70% 辨識度取決於髮型輪廓，通常建議連同頭髮執行「換整顆頭（Head Swap）」。
        </div>
        <div class="grid-2">
          <div class="card">
            <h4>方案 1：Crop-and-Stitch 局部隔離（最高精度）</h4>
            <ul>
              <li>用 <code>SAM 2</code>（換頭）或 <code>Face Parsing</code>（換臉）框選頭部，在脖子與衣領交界處執行<strong>遮罩羽化（Mask Feathering）</strong>。</li>
              <li>透過 <code>Inpaint Crop &amp; Stitch</code> 節點僅裁切並放大頭部送入 H3 或 Wan VACE 重繪，完成後無損貼回原座標——身體、制服與背景 <strong>100% 保留原始像素</strong>。</li>
            </ul>
          </div>
          <div class="card">
            <h4>方案 2：LivePortrait Anime Mode（極速零閃爍）</h4>
            <ul>
              <li>採「幾何變形場（Motion Warping）」而非重畫像素，讀取原動畫眨眼、挑眉、張嘴關鍵點直接驅動角色大頭照。</li>
              <li>速度僅數秒且眼睛畫風 100% 不走樣，適合正側臉特寫迷因與快速預演。</li>
            </ul>
          </div>
        </div>
      </div>

      <div id="a-3d" class="tab-panel">
        <div class="grid-2">
          <div class="card">
            <h4>3D 動畫無閃爍工業級路線（銜接 Spoke B）</h4>
            <p>使用 <code>GVHMR</code> 或 <code>WHAM</code> 直接從原動畫影片反推 SMPL-X 3D 空間骨架運動數據，匯入 <strong>Blender 4.5</strong> 進行比例感知骨骼重定向（Retargeting）套用至自有 VRM/FBX 模型直接渲染，徹底根除 AI 影片常見的手指變形與幀間閃爍。</p>
          </div>
          <div class="card">
            <h4>雙軌音畫同步保險</h4>
            <p>針對語氣極端誇張的動畫台詞，在 H3 生成畫面的同時並聯一條音訊管線：<code>UVR5</code> 分離原人聲 → <code>RVC</code> 100% 保留原聲優節奏與喘息變聲（或 <code>GPT-SoVITS / CosyVoice</code> 改詞）→ <code>LatentSync 1.6</code> 微調唇形並與原 BGM 混音。</p>
          </div>
        </div>
      </div>
    </section>

    <!-- 三、Spoke D -->
    <section id="spoke-d">
      <div class="section-header">
        <h3>三、Spoke D（新增）：角色音色鍛造廠與零樂理 AI 音樂／翻唱工坊</h3>
        <span class="section-tag">CAM++ • SenseVoice • GPT-SoVITS • ACE-Step 1.5 • RVC (RMVPE)</span>
      </div>

      <div class="flow-box">[散落各集大雜燴音檔] ─► BS-Roformer(去音樂) ─► ClearerVoice/DeepFilterNet3(去音效/去混響) ─► Apollo(48kHz修復)
         │
         ▼
   Silero VAD(1.5-8s切分) ─► 3D-Speaker CAM++(聲紋相似度>0.70自動撈取) ─► UTMOS淘汰 ＋ -23 LUFS歸一化
         │
         ▼
   Smart Merging(過短碎片匹配拼接) ＋ 口頭禪去重 ＋ SenseVoice情緒標註 ─► 課程學習微調(GPT-SoVITS / CosyVoice / RVC)</div>

      <div class="grid-2">
        <div class="card">
          <h4>配角素材短且平淡？三大補齊「演技」技法</h4>
          <ul>
            <li><strong>跨說話人情感遷移：</strong>載入配角微調權重鎖定音色，推理參考音改放「其他激動角色或真人錄製的哭喊片段」，直接遷移音高曲線與顫音。</li>
            <li><strong>真人演技 ＋ RVC 變聲：</strong>仰天長嘯、戰鬥嘶吼等極端情緒，由真人或高表現力聲線演出底音再過 RVC，保留 100% 戲劇張力。</li>
            <li><strong>合成資料自舉擴增（Bootstrapping）：</strong>生成多情緒合成語音，經 <code>CAM++ &gt; 0.75</code> 與 <code>UTMOS</code> 篩選後回灌二次微調。</li>
          </ul>
        </div>
        <div class="card">
          <h4>不懂樂理如何寫歌 ＋ 讓角色不走音完整唱歌？</h4>
          <ul>
            <li><strong>兩段式接力：</strong>講話模型（TTS）直接唸歌詞會像唸經，必須先由本地 LLM 產出帶 <code>[Verse]/[Chorus]</code> 標籤的歌詞，交給 <strong>ACE-Step 1.5</strong>（支援局部重繪 Repaint）、<strong>YuE2</strong> 或 <strong>DiffRhythm 2</strong>（10 秒抽卡）生成完整原唱導唱。</li>
            <li><strong>AI 翻唱三階段洗乾聲：</strong><code>BS-Roformer</code>（去伴奏）→ <code>Mel-Band Roformer Karaoke</code>（去合音防破音）→ <code>UVR-DeEcho-DeReverb</code>（去殘響）。</li>
            <li><strong>絕不五音不全的物理鎖定：</strong>RVC / Seed-VC 透過 <strong>RMVPE 每 10ms 硬鎖定基頻（F0）</strong>、<code>ContentVec</code> 解耦發音與音色，跨音域設 <code>Transpose ±12</code>（八度移調 100% 貼合和弦），搭配 FAISS Index 消除講話腔。</li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 四、Spoke C -->
    <section id="spoke-c">
      <div class="section-header">
        <h3>四、Spoke C 升級藍圖：視訊通話感 2D/3D 動畫 AI 虛擬夥伴</h3>
        <span class="section-tag">Elio Persona • Full-Duplex &lt;1.5s • 3-Layer Motion Blending</span>
      </div>

      <div class="flow-box">麥克風 ─► Silero VAD (插話打斷 &lt;300ms) ─► SenseVoice / Qwen3-ASR (文字+情緒)
   ─► R9700 本地 LLM (雙層記憶 + 輸出 [emotion:shy][gesture:nod] 演戲標籤)
   ─► 串流標籤攔截器 ─┬─► 純文字 ─► 句級串流 Qwen3-TTS / CosyVoice + 個人 RVC ─► 音訊輸出 + 音素對嘴
                      └─► 控制標籤 ─► WebSocket 即時驅動 2D Live2D / 3D VRM 表情與肢體</div>

      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>比較維度</th>
              <th>2D 動畫角色（Live2D Cubism / Inochi2D）</th>
              <th>3D 動畫角色（VRM / Blender 三渲二）</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>賽璐珞畫風還原度</strong></td>
              <td>極高（100% 原汁原味手繪質感與二次元符號差分）</td>
              <td>中高（透過 MToon / LilToon 著色器與法線編輯達成三渲二）</td>
            </tr>
            <tr>
              <td><strong>動作與視訊房間融合</strong></td>
              <td>轉頭受限於 ±30°、大動作需預繪手臂差分；背景分層需靠濾鏡融合</td>
              <td>360° 全空間自由移動、可接 <code>EMAGE</code> 語音生成手勢，角色與房間共享真實光影景深</td>
            </tr>
            <tr>
              <td><strong>三層動作混合與框架</strong></td>
              <td>底層呼吸眨眼 ＋ 音訊對嘴 ＋ 標籤觸發；框架：<code>Open-LLM-VTuber</code>、<code>airi</code></td>
              <td>Spring Bone 物理 ＋ <code>uLipSync</code> ＋ 52 組 ARKit Blendshape；引擎：<code>Godot 4 / Unity / Amica</code></td>
            </tr>
            <tr>
              <td><strong>視訊通話沉浸感技巧</strong></td>
              <td colspan="2">等效 35–50mm 半身構圖 ＋ 隨現實時間變化的動態房間光影 ＋ 背景景深虛化（DoF）＋ Perlin Noise 微幅鏡頭呼吸感晃動。</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 五、Server Admin Agent -->
    <section id="admin-agent">
      <div class="section-header">
        <h3>五、Hub 特權擴充：Discord 全權伺服器管理代理人（Server Admin Agent）</h3>
        <span class="section-tag">discord-admin-mcp • Hermes 特權層 • Workstation W2 Guard</span>
      </div>

      <div class="callout danger">
        <strong>最高安全紅線：</strong>絕不讓 LLM 無防護直接操作 Discord Administrator 權限！所有寫入動作強制經由 <code>Workstation W2 Guard</code> 分級策略引擎審核，徹底防範 Prompt Injection 或誤判導致刪頻道炸群。
      </div>

      <div class="grid-3">
        <div class="card">
          <h4>L0 唯讀與災難備份 <span class="pill emerald">自動</span></h4>
          <ul>
            <li>盤點全伺服器頻道、身分組與成員活躍度統計。</li>
            <li>定期將完整伺服器架構（分類、權限覆寫、置頂、Webhook）匯出 JSON 快照備份至 <code>/mnt/backup6tb</code>。</li>
          </ul>
        </div>
        <div class="card">
          <h4>L1 日常維運與策展 <span class="pill blue">自動＋審計</span></h4>
          <ul>
            <li>新開 Spoke 時一鍵套用模板建立分類與頻道。</li>
            <li>自動將 <code>#ai-media</code> 高讚作品搬運至 <code>#showcase</code>，精華提示詞經 <code>ai-inbox</code> 寫入 LanceDB。</li>
            <li>自動歸檔 30 天無活動討論串、維護 <code>#rules / #faq</code>。</li>
          </ul>
        </div>
        <div class="card">
          <h4>L2 破壞性高風險操作 <span class="pill rose">W2 按鈕核准</span></h4>
          <ul>
            <li>刪除頻道／分類、修改 <code>Administrator</code> 或 <code>@everyone</code> 權限。</li>
            <li>大量刪除訊息（Purge）、踢出或封鎖成員。</li>
            <li>強制彈出 W2 Discord Diff 確認卡片，須本人點擊放行。</li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 六、Spoke E -->
    <section id="spoke-e">
      <div class="section-header">
        <h3>六、Spoke E（新增）：自主多角色動畫茶水間生態系</h3>
        <span class="section-tag">#ai-lounge • #roleplay • Webhook Orchestrator</span>
      </div>

      <div class="grid-2">
        <div class="card">
          <h4>核心架構：單一 Bot ＋ Webhook 角色偽裝</h4>
          <ul>
            <li><strong>超越 Tupperbox：</strong>無需為 10 位角色註冊 10 個 Bot Token（避免 Rate Limit 封鎖），單一後端引擎透過 Channel Webhook 動態指定 <code>username</code> 與 <code>avatar_url</code> 呈現多位角色同框互動。</li>
            <li><strong>統一角色卡契約（Character Card V2 擴充）：</strong>標準 JSON/YAML 同時綁定人設、口癖、<code>voice_model_id</code>、<code>lora_trigger</code>、三視圖路徑與人際關係表，實現「一卡通用於茶水間、虛擬夥伴與 RPG」。</li>
          </ul>
        </div>
        <div class="card">
          <h4>發言權仲裁器與防無限迴圈護欄</h4>
          <ul>
            <li><strong>導演節點（Turn-Taking Director）：</strong>每句話後由輕量 LLM 輸出 JSON 決定下一位接話角色、意圖（吐槽／附和／轉題）或自然結束（<code>END</code>）。</li>
            <li><strong>能量值與冷卻機制：</strong>無人插話時，單輪自主閒聊上限 6–10 句即自動休眠，杜絕半夜兩個 Bot 無限互回燒滿 GPU。</li>
            <li><strong>長期關係演進：</strong>搭配 <code>LanceDB + Graphiti</code> 記住彼此恩怨與玩家插話內容；進駐 <code>#ai-lounge</code> 語音頻道即可變身「多角色 AI 廣播劇」。</li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 七、Spoke F -->
    <section id="spoke-f">
      <div class="section-header">
        <h3>七、Spoke F（新增）：多模態互動式 RPG 冒險遊戲引擎</h3>
        <span class="section-tag">#ai-story-room • Deterministic State + Tiered Media</span>
      </div>

      <div class="grid-2">
        <div class="card">
          <h4>確定性狀態機 ＋ 雙軌敘事導演</h4>
          <ul>
            <li><strong>規則歸程式（SQLite）：</strong>精準記錄玩家 HP/MP、背包道具、地圖位置、NPC 好感度、劇情旗標（Flags）與 D20 擲骰檢定，徹底消除 LLM 吃書或算錯血量。</li>
            <li><strong>分飾多角與操作介面：</strong>主 Bot 負責旁白 Embed 場景卡、Webhook 切換各 NPC 頭像發言；每回合提供 3–4 個 <strong>Discord 互動按鈕（Buttons / Select Menu）</strong>，同時永遠開放「自由輸入行動」。</li>
            <li><strong>存檔與分歧重播：</strong>支援 <code>/rpg save</code>、<code>/rpg load</code>、<code>/rpg rewind</code>（回溯抉擇點走另一條世界線）與一鍵匯出冒險故事書。</li>
          </ul>
        </div>
        <div class="card">
          <h4>分層多模態影音演出管線（兼顧流暢與電影感）</h4>
          <ul>
            <li><strong>L1 即時回合層（3–8 秒，每回合必出）：</strong>呼叫 <code>FLUX 3 Klein / Qwen-Image-2.1</code>（鎖定 Visual Bible 畫風與角色 LoRA）生場景插畫 ＋ <code>CosyVoice / RVC</code> 產出旁白與角色語音（語音檔或語音頻道即時播報）。</li>
            <li><strong>L2 動態事件層（15–30 秒，重點劇情）：</strong>觸發 <code>LTX-2.5</code> 5 秒動態預演，或用 <code>LivePortrait</code> 讓 NPC 立繪說話。</li>
            <li><strong>L3 電影過場層（BATCH 非同步，章節高潮）：</strong>排入 <code>MiniMax H3 Ref2VA</code>，結合場景首幀、角色三視圖與語音軌直接渲染 24fps 帶口型與立體聲的完整劇情動畫，戰役結束自動剪輯成「專屬冒險電影」。</li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 八、模型總表 -->
    <section id="model-matrix">
      <div class="section-header">
        <h3>八、全系統開源模型技術總表（可即時搜尋篩選）</h3>
        <span class="section-tag">100% Local Open-Source Stack</span>
      </div>

      <div class="filter-bar">
        <input type="text" id="modelSearch" class="search-input" placeholder="搜尋模型名稱、用途或 Spoke（例如 H3、RVC、SAM）..." />
        <button class="tab-btn active" data-cat="all">全部</button>
        <button class="tab-btn" data-cat="video">影音／圖像</button>
        <button class="tab-btn" data-cat="audio">語音／歌唱</button>
        <button class="tab-btn" data-cat="vtuber">虛擬夥伴／3D</button>
        <button class="tab-btn" data-cat="agent">大腦／Discord</button>
      </div>

      <div class="table-wrap">
        <table id="modelTable">
          <thead>
            <tr>
              <th>類別</th>
              <th>模型 / 工具名稱</th>
              <th>核心職責與技術亮點</th>
              <th>歸屬 Spoke</th>
            </tr>
          </thead>
          <tbody>
            <tr data-cat="video"><td>影音生成</td><td><strong>MiniMax H3 Ref2VA</strong></td><td>多模態混合參考（9圖/3影/3音），動畫角色替換、長片與 RPG L3 電影過場主力</td><td>Spoke A / F</td></tr>
            <tr data-cat="video"><td>影音替換</td><td><strong>Wan 2.2-Animate / Wan VACE / MoCha</strong></td><td>角色動作遷移＋Relighting LoRA、景物局部抽換、無骨架誇張 2D 動畫替換</td><td>Spoke A</td></tr>
            <tr data-cat="video"><td>圖像分割</td><td><strong>SAM 2 / SAM 3 ＋ Inpaint Crop &amp; Stitch</strong></td><td>時空動態遮罩追蹤、脖子羽化局部換頭，確保身體與背景 100% 像素零重繪</td><td>Spoke A</td></tr>
            <tr data-cat="video"><td>表情對嘴</td><td><strong>LivePortrait (Anime) / LatentSync 1.6</strong></td><td>二次元幾何變形極速驅動、擴散級精準唇形同步</td><td>Spoke A / C / F</td></tr>
            <tr data-cat="video"><td>快速插畫</td><td><strong>FLUX 3 Klein / Qwen-Image-2.1 / LTX-2.5</strong></td><td>RPG L1 每回合即時動畫插畫與 L2 動態預演</td><td>Hub / Spoke F</td></tr>
            <tr data-cat="audio"><td>洗音撈取</td><td><strong>BS-Roformer / ClearerVoice / CAM++ / SenseVoice</strong></td><td>去音樂、去音效去殘響、48kHz 修復、聲紋自動撈取配角台詞與情緒標註</td><td>Spoke D</td></tr>
            <tr data-cat="audio"><td>語音克隆</td><td><strong>CosyVoice 3 / GPT-SoVITS v4-v5 / Qwen3-TTS</strong></td><td>少樣本微調、句級低延遲串流、跨說話人情感遷移</td><td>Spoke C / D / E / F</td></tr>
            <tr data-cat="audio"><td>AI 寫歌</td><td><strong>ACE-Step 1.5 / YuE2 / DiffRhythm 2</strong></td><td>不懂樂理端到端詞曲編唱生成、支援局部重繪（Repaint）與 10 秒快速抽卡</td><td>Spoke D</td></tr>
            <tr data-cat="audio"><td>歌聲轉換</td><td><strong>RVC v2 (RMVPE) / Seed-VC</strong></td><td>每 10ms 硬鎖定基頻音準不走音、±12 八度移調、完整保留抖音與換氣</td><td>Spoke A / C / D</td></tr>
            <tr data-cat="vtuber"><td>虛擬夥伴</td><td><strong>Open-LLM-VTuber / airi / Godot 4 (VRM)</strong></td><td>2D Live2D 與 3D 三渲二視訊通話渲染、三層動作混合、<code>uLipSync</code> 對嘴</td><td>Spoke C</td></tr>
            <tr data-cat="vtuber"><td>3D 動捕</td><td><strong>GVHMR / WHAM ＋ EMAGE ＋ Blender 4.5</strong></td><td>影片反推 3D 骨架重定向、語音即時生成上半身自然手勢</td><td>Spoke B / C</td></tr>
            <tr data-cat="agent"><td>核心大腦</td><td><strong>Qwen3.8 (27B/Flash) / Cydonia 24B (:8080)</strong></td><td>Hermes 總控、Server Admin 決策、多角色茶水間導演與 RPG GM 敘事</td><td>Hub / 全站</td></tr>
            <tr data-cat="agent"><td>記憶與安全</td><td><strong>LanceDB (rag-mcp) / Graphiti / W2 Guard</strong></td><td>統一多模態檢索、角色恩怨時間軸圖譜、Discord 高風險管理動作確認閘道</td><td>Hub / Spoke E / F</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 九、GPU 排程 -->
    <section id="gpu-schedule">
      <div class="section-header">
        <h3>九、gpu-lease 算力排程與雙卡／三卡負載分配</h3>
        <span class="section-tag">1250W PSU 護欄 • 64GB DDR5 RAM</span>
      </div>

      <div class="gpu-toggle">
        <button class="active" data-gpu="dual">現行雙卡配置（R9700 32GB ＋ RTX 5080 16GB）</button>
        <button data-gpu="tri">未來三卡擴充（＋ RTX 3090 24GB on PCIe 4.0 x4）</button>
      </div>

      <div id="gpu-dual" class="grid-2">
        <div class="card">
          <h4>AMD R9700 32GB（ROCm — 常駐 LLM 主力）</h4>
          <ul>
            <li>統一端點 <code>:8080</code>（<code>iq3s</code> 主力 / <code>fast</code> / <code>q6</code> / <code>cydonia</code>）。</li>
            <li>承載所有文字推論：Hermes、Server Admin、Spoke E 茶水間導演、Spoke F RPG GM、歌詞編劇與 Elio 對話大腦。</li>
            <li>全程常駐不與視覺顯卡搶佔，確保對話響應零冷啟動。</li>
          </ul>
        </div>
        <div class="card">
          <h4>NVIDIA RTX 5080 16GB（CUDA 13 — 視覺與影音排程）</h4>
          <ul>
            <li><strong>HIGH 優先：</strong>Elio 視訊夥伴即時語音與渲染、RPG L1 單回合插畫（FLUX 3 Klein）與配音。</li>
            <li><strong>INTERACTIVE 優先：</strong>SAM 2 遮罩、RVC 變聲、LTX-2.5 預演、ACE-Step 音樂生成。</li>
            <li><strong>BATCH 離線排程：</strong>MiniMax H3 Ref2VA 電影過場與長片渲染、GPT-SoVITS / RVC 批次微調訓練。</li>
          </ul>
        </div>
      </div>

      <div id="gpu-tri" class="grid-3" style="display:none;">
        <div class="card">
          <h4>AMD R9700 32GB（LLM 大腦）</h4>
          <ul>
            <li>專職全站大語言模型推論與多角色並發對話，零搶佔。</li>
            <li>支援更大上下文與無審查創作模型（M16 盲評升級）。</li>
          </ul>
        </div>
        <div class="card">
          <h4>NVIDIA RTX 5080 16GB（高速視覺／渲染）</h4>
          <ul>
            <li>專職高速影像與影片生成：MiniMax H3 Ref2VA、FLUX 3 Klein、Wan 2.2-Animate、LTX-2.5 與 RPG L1–L3 視覺輸出。</li>
          </ul>
        </div>
        <div class="card">
          <h4>NVIDIA RTX 3090 24GB（語音常駐＋高顯存 3D）</h4>
          <ul>
            <li><strong>徹底解除語音搶卡等待：</strong>常駐 Elio 全雙工語音、多角色即時 TTS/RVC 與 LanceDB 聲紋入庫。</li>
            <li>離線時段解鎖高顯存 3D（TRELLIS 64³ / X-Part / Puppeteer）。</li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 十、路線圖 -->
    <section id="roadmap">
      <div class="section-header">
        <h3>十、分階段實作路線圖（對齊 ADR-001）與新子專案開立規範</h3>
        <span class="section-tag">Execution Order &amp; Spoke Checklist</span>
      </div>

      <div class="grid-2">
        <div class="card">
          <h4>四階段推進順序</h4>
          <ol>
            <li><strong>階段一（進行中）：</strong>完成 <code>Spoke B（3D Factory）</code> 跨引擎 3D 與遊戲實戰。</li>
            <li><strong>階段二（緊接啟動）：</strong>完成「本地 Coding Agent／Hermes／OpenClaw／Discord Bot 調校」專項，並落地 <code>Discord Server Admin Agent + W2 Guard</code>。</li>
            <li><strong>階段三（音畫底座）：</strong>開立 <code>Spoke D（Audio &amp; Music Lab）</code> 輸出標準化洗音／訓練／歌唱 API，同步反哺 <code>Spoke A（H3 動畫二創）</code> 與 <code>Spoke C（Elio 視訊夥伴）</code>。</li>
            <li><strong>階段四（多角色互動與遊戲）：</strong>共用 Character Card V2 契約，依序開立 <code>Spoke E（自主茶水間）</code> 與 <code>Spoke F（多模態 RPG）</code>，隨 RTX 3090 到位解鎖全並發體驗。</li>
          </ol>
        </div>
        <div class="card">
          <h4>新子專案開立標準檢查表（Notebook 必備）</h4>
          <ul>
            <li>建立獨立本地目錄、GitHub Repo 與 <code>init-gdrive-sync</code> 雙向同步。</li>
            <li>開立專屬 Gemini Notebook，並於主控 Notebook 掛載其 <code>CURRENT_STATE</code>。</li>
            <li>強制呼叫統一 LLM 端點（<code>:8080</code>）與 <code>gpu-lease</code> 顯存租約。</li>
            <li>模型權重一律軟連結至 <code>/mnt/c/ai_models/_store</code>（嚴禁覆寫 <code>protected</code> 資產）。</li>
            <li>所有 Discord 高風險操作一律串接 <code>Workstation W2 Guard</code> 按鈕核准。</li>
          </ul>
        </div>
      </div>
    </section>

    <footer>
      <span>AI Workstation Hub + Spokes Reference Architecture • 生成日期：2026-12-13</span>
      <span>單一獨立 HTML 檔案 — 可直接於瀏覽器開啟或貼入 Google Sites「內嵌程式碼」發布</span>
    </footer>
  </main>

  <script>
    // Sidebar active highlight
    const navLinks = document.querySelectorAll('.nav-link');
    navLinks.forEach(link => {
      link.addEventListener('click', () => {
        navLinks.forEach(l => l.classList.remove('active'));
        link.classList.add('active');
      });
    });

    // Spoke A Tabs
    document.querySelectorAll('.tabs .tab-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const group = btn.parentElement;
        group.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        const targetId = btn.getAttribute('data-target');
        const section = group.parentElement;
        section.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
        document.getElementById(targetId).classList.add('active');
      });
    });

    // Model Table Filter & Search
    const searchInput = document.getElementById('modelSearch');
    const catBtns = document.querySelectorAll('.filter-bar .tab-btn');
    const rows = document.querySelectorAll('#modelTable tbody tr');
    let activeCat = 'all';

    function filterModels() {
      const q = searchInput.value.trim().toLowerCase();
      rows.forEach(row => {
        const cat = row.getAttribute('data-cat');
        const text = row.innerText.toLowerCase();
        const matchCat = activeCat === 'all' || cat === activeCat;
        const matchText = !q || text.includes(q);
        row.style.display = (matchCat && matchText) ? '' : 'none';
      });
    }

    searchInput.addEventListener('input', filterModels);
    catBtns.forEach(btn => {
      btn.addEventListener('click', () => {
        catBtns.forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        activeCat = btn.getAttribute('data-cat');
        filterModels();
      });
    });

    // GPU Toggle
    const gpuBtns = document.querySelectorAll('.gpu-toggle button');
    gpuBtns.forEach(btn => {
      btn.addEventListener('click', () => {
        gpuBtns.forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        const mode = btn.getAttribute('data-gpu');
        document.getElementById('gpu-dual').style.display = mode === 'dual' ? 'grid' : 'none';
        document.getElementById('gpu-tri').style.display = mode === 'tri' ? 'grid' : 'none';
      });
    });
  </script>
</body>
</html>
'''

filename = "AI_Workstation_Creative_Spokes_Blueprint.html"
with open(filename, "w", encoding="utf-8") as f:
    f.write(html_content)

print(f"Generated {filename} successfully ({len(html_content)} bytes).")

```

```text?code_stdout&code_event_index=1
Generated AI_Workstation_Creative_Spokes_Blueprint.html successfully (35481 bytes).

```

已完成整合本對話串所有技術與你新提出的三大 Discord 多 Agent 構想，並嚴格對齊 **AI Workstation「Hub + Spokes」架構**、**2026-12-13 ADR-001 策略**與你現有 Discord Server（`NeoJustin215's server`）頻道佈局，產出以下兩份可直接留作後續各專案 Notebook 基礎參考的完整文件與網頁檔案：

[AI Workstation 創作與多模態互動子專案藍圖（影音生成・語音歌唱・虛擬夥伴・Discord 多 Agent 生態）](https://docs.google.com/document/d/1ZTKoGLV8x4qJNsrqIwv7-9lPoAq3i_qn3Awrtqm4j5g/edit?usp=drivesdk&ouid=108728735932962235577)
[file-tag: drive-uploaded-file-1ZTKoGLV8x4qJNsrqIwv7-9lPoAq3i_qn3Awrtqm4j5g]

獨立互動式網頁檔案（HTML，支援離線瀏覽與直接貼入 Google Sites「內嵌程式碼」發布）：
[file-tag: code-generated-file-32111ba1-0d53-4cf5-af61-feb45d481668]

---

### 核心架構延伸分析（針對你新提出的三大 Discord 系統）

結合你現有的伺服器頻道（`#roleplay`、`#character-creation`、`#ai-lounge`、`#ai-story-room`、`#ai-voice-chat` 等）與 Bots（`Hermes`、`OpenClaw`、`Workstation W2 Guard`、`Tupperbox`、`Elio Bot`），這三套新構想最適合拆成 **1 個 Hub 特權模組 ＋ 3 個新增 Spokes** 進行模組化整合：

#### 1. Hub 特權擴充：Discord 全權伺服器管理代理人（Server Admin Agent）
* **工程定位：** 透過 `discord.py v2+` 封裝為 `discord-admin-mcp` 掛載到受信任的 **Hermes** 主大腦，取代繁瑣的手動伺服器管理。
* **延伸功能：** 新開 Spoke 時一鍵生成標準分類與頻道權限、自動將 `#ai-media` 高互動作品策展搬運至 `#showcase` 並經 `ai-inbox` 入庫 `LanceDB`、自動歸檔逾 30 天無活動討論串，以及定期將全伺服器架構（分類、權限、身分組、Webhook）匯出 JSON 災難還原快照至 `/mnt/backup6tb`。
* **最關鍵的安全防線：** 絕不讓 LLM 裸奔行使 Administrator 權限。所有操作強制分為 **L0 唯讀／備份（自動）**、**L1 日常公告與建串（自動＋寫入審計日誌）**、**L2 破壞性操作（刪頻道、改管理權限、批量刪訊、踢封成員）**——凡觸及 L2 一律強制攔截並透過現有 **`Workstation W2 Guard`** 彈出 Discord Diff 確認按鈕，由你點擊放行，杜絕誤判或 Prompt Injection 導致炸群。

#### 2. Spoke E（新增）：自主多角色動畫茶水間生態系（Autonomous Multi-Character Lounge）
* **單一 Bot ＋ Webhook 角色偽裝（超越現有 Tupperbox）：** 不需要為 10 位角色註冊 10 個 Bot Token（避免觸發 Discord Rate Limit），由單一後端引擎透過 Channel Webhook 動態指定角色名稱與頭像，即可在 `#ai-lounge` 或 `#roleplay` 呈現多位動畫角色同框互動。
* **發言權仲裁器（Turn-Taking Orchestrator）防失控：** 自主互聊最大的工程風險是「兩個 Bot 無限互相回覆把本地 GPU 燒滿」。每次發言後由極輕量的導演節點決定「下一句誰接話、吐槽還是自然結束（`END`）」，並綁定**能量值與冷卻護欄**（無人插話時最多連續 6–10 句即自動休眠），當你隨時插話時立刻喚醒並把你自然帶入話題。
* **統一角色卡契約與語音延伸：** 以擴充版 **Character Card V2（JSON/YAML）** 統一綁定人設、口癖、`voice_model_id`、畫風 LoRA 與三視圖路徑，做到**「一卡通用於茶水間、Elio 虛擬夥伴與 RPG 系統」**；搭配 `LanceDB + Graphiti` 記住角色間的恩怨情仇，進駐 `#ai-lounge` 語音頻道即可直接變成「多角色即時 AI 廣播劇」。

#### 3. Spoke F（新增）：多模態互動式 RPG 冒險遊戲引擎（Multimodal AI Game Master）
* **規則歸程式、敘事歸 LLM（杜絕吃書）：** 由 Python + SQLite 建立**確定性遊戲狀態機**，嚴格追蹤血量、背包、地點、NPC 好感度、劇情旗標與 D20 擲骰檢定；每回合由 GM 導演算出狀態變更後，主 Bot 發出旁白 Embed 卡片、Webhook 切換各 NPC 分飾多角，並附上 **3–4 個 Discord 互動按鈕（Buttons / Select Menu）** 同時保留自由行動輸入。
* **分層多模態影音演出（兼顧跑團流暢度與動畫電影感）：**
  * **L1 即時回合層（3–8 秒，每回合必出）：** 呼叫 RTX 5080 的 **FLUX 3 Klein / Qwen-Image-2.1**（鎖定 Visual Bible 場景一致性）產出動畫插畫，同步用 **CosyVoice 3 / GPT-SoVITS / RVC** 產出旁白與角色語音（語音訊息或在 `#ai-story-room` 即時播報）。
  * **L2 動態事件層（15–30 秒，重要戰鬥／特寫）：** 觸發 **LTX-2.5** 5 秒動態預演，或用 **LivePortrait** 驅動 NPC 說話立繪。
  * **L3 電影級過場層（BATCH 非同步，章節高潮／劇終回顧）：** 透過 `gpu-lease` 排入 **MiniMax H3 Ref2VA**，將該章節的場景首幀、角色三視圖設定板與合成好的旁白／NPC 音軌直接生成 **24fps 帶動作、口型同步與 32kHz 立體聲的完整劇情動畫**，戰役結束還可自動剪輯成專屬冒險電影並支援 `/rpg rewind` 分歧世界線重玩。

---

### 與既有專案排程及雙卡／三卡資源的銜接

* **遵循 ADR-001 開發順序：** 維持現行節奏——先完成 **Spoke B（3D Factory）** $\rightarrow$ 執行「本地 Agent／Hermes／OpenClaw／Discord Bot 調校」專項並同步落地 **Discord Server Admin Agent** $\rightarrow$ 開立 **Spoke D（Audio & Music Lab）** 產出標準洗音／訓練／唱歌 API 供 **Spoke A（H3 動畫二創）** 與 **Spoke C（Elio 視訊夥伴）** 呼叫 $\rightarrow$ 最後共用角色卡與音畫 API 落地 **Spoke E（自主茶水間）** 與 **Spoke F（多模態 RPG）**。
* **硬體排程分工：** 現行雙卡由 **R9700 32GB** 常駐 `:8080` LLM 承載所有對話、導演與 GM 邏輯，**RTX 5080 16GB** 透過 `gpu-lease`（`HIGH / INTERACTIVE / BATCH`）錯峰處理生圖、語音與 H3 渲染；未來第三張 **RTX 3090 24GB** 到位後，將專責常駐 Elio 全雙工語音與多角色即時 TTS/RVC 服務，徹底消除語音聊天與視覺生成搶卡的等待時間。

---

**Google Sites 使用提示：** 下載上方的 `AI_Workstation_Creative_Spokes_Blueprint.html` 後，除了可直接在瀏覽器離線開啟（內建側邊導覽、Spoke A 分頁切換、可即時搜尋的模型技術總表，以及雙卡／三卡排程切換器），也可以在 Google Sites 編輯頁面點選右側 **「嵌入（Embed）」→「嵌入程式碼（Embed code）」**，將 HTML 原始碼完整貼入即可直接發布成互動式技術文件網站。

後續當你準備開立其中某一個新子專案的獨立 Notebook 時，想先針對哪一個 Spoke（例如 `discord-admin-mcp` 權限規格、Spoke D 洗音腳本，或 Spoke F RPG 狀態機資料庫 Schema）產出細部設計規格書？

Powered by Gemini Exporter (https://www.ai-chat-exporter.com)
