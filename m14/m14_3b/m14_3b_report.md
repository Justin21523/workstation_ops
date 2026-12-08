# M14-3b 驗收報告（音訊、影片入庫；地基修正 0a–0e）

## 結論（先看這裡）

- **0a–0e 與 B1–B6 全部通過，沒有觸發停止條件**（B5 無重複、無 OOM；B2 說話者正確率 91.8%，遠高於 60% 警戒線）。  
- LanceDB `multimodal_chunks` 現有 **998 筆**：project\_docs 文字 868、personal\_inbox（文字 15、圖 4、PDF 3）、h3\_reference 語音 101＋關鍵幀 7。M14-3 的文字題檢索沒有退步（文字題子集 hit@5：不重排 0.892、重排 0.946，音視訊入庫後重量結果相同）。  
- 沒改 H3 程式、DB、`ai-comfyui.service`；沒動 LoRA／RVC／原始參考音；`/mnt/c/ai_tools/rag/venv` 沒有安裝任何 whisperx／pyannote（torch 仍是 2.14.1+cu130）。

## 本輪相依與決策（你核准的選項 B）

- 新 venv `/mnt/c/ai_tools/rag/venv_whisperx`（6.5 GB）：torch 2.14.1+cu130、whisperx 3.7.2、faster-whisper 1.2.1、ctranslate2 4.9.2、**pyannote.audio 4.2.0**、scenedetect 0.7.4。完整清單 `evidence/venv_whisperx_freeze.txt`。  
- **whisperx 3.7.2 宣告 `pyannote-audio<4`**，我用 pyannote 4.2.0 覆蓋安裝（uv 不阻擋）：whisperx 的 ASR（faster-whisper）與 wav2vec2 字詞對齊正常；但它內建的 **pyannote VAD 在 pyannote 4 會報錯**（`use_auth_token`），所以 VAD 改用 **silero**；說話者分離不經 whisperx，直接用 pyannote 4 pipeline 跑本機 `pyannote-community-1`，再依字詞時間重疊把標籤合併到段落。  
- ⚠ **silero VAD 第一次從 GitHub 下載了 repo**（快取在 `/mnt/c/ai_cache/torch/hub`，`TORCH_HOME` 由 ai-inbox 明確設定）；之後的執行都讀快取，不再連網（稽核的 lease.log 無 "Downloading"）。其餘模型（large-v3、community-1、wav2vec2）都是本機檔、`HF_HUB_OFFLINE=1`。  
- 對齊模型 `facebook/wav2vec2-base-960h`（公開、不需 token）下載到 `/mnt/c/ai_models/audio/align/wav2vec2-base-960h`，之後離線讀取。目前**只有英文有字詞對齊**；其他語言只有段落級時間戳（沒有字詞對齊）。  
- extractor\_version 會記錄實際版本：`whisperx 3.7.2 (faster-whisper 1.2.1, ctranslate2 4.9.2) large-v3 local ct2 fp16, vad=silero; align=wav2vec2-base-960h(en); diarization=pyannote.audio 4.2.0 community-1`；影片關鍵幀記 `scenedetect 0.7.4 ContentDetector(...)`。

## 實作

- 一次 `scan --apply` 仍只申請 **1 次** BATCH 租約；`lease_driver.py` 在租約內依序跑：ASR worker（venv\_whisperx）→ 登記語音 chunk → 產生嵌入工作 → 嵌入 worker（rag venv）。主程式仍不 import torch。  
- 影片：CPU 上（venv\_whisperx 子行程）用 PySceneDetect `ContentDetector` 切場景、取每個場景的中間幀存 `rag_store/keyframes/<sha>/`，關鍵幀走圖片嵌入（`media_type=video`，timestamp\_start/end＝場景起迄）；音軌用 ffmpeg 抽成 16 kHz wav 走 ASR（`media_type=audio`，語音 chunk 的 file\_path 仍是影片檔）。同一影片的關鍵幀與語音 chunk 共用 `source_sha256`，tags 內另有 `source_sha256:<sha>`。  
- h3\_reference domain：兩支預覽影片，唯讀不搬移，`truth_scope=observed`，tags 含 `test_asset`（沒有標成 canonical）。  
- 音訊 chunk：一個說話者連續、字詞間隔 ≤1.5 秒、≤30 秒為一個 chunk；`caption_or_text`＝逐字稿，`speaker_id`＝pyannote 標籤。  
- `rag-query` 新增 `--media text|pdf|image|audio|video` 與 `--domain h3_reference`；結果顯示 `[mm:ss–mm:ss]` 時間戳與說話者。`media_type` 值與篩選條件逐字對應（已實測四種 `--media`）。  
- 修了一個我自己寫的 bug：`lease_driver.py` 的 SIGTERM 處理在等待子行程時重入 `Popen.wait`，造成搶佔時要等滿 8 秒被 SIGKILL；已改成只轉送訊號、不重入，修正後搶佔 0.39 秒結束、不需要 SIGKILL。

## 補充項目

- 鏡像裡的測試檔 `m14_3b_mirrortest_*_probe.txt` 已刪除（只刪這一個）。  
- **systemd-run 離線驗證**：`systemd-run --user --wait ... ai-inbox scan --apply --path .../inbox --media audio`（沒有互動式 shell、`HF_HUB_OFFLINE=1`）成功：28.8 秒、2 個音訊檔入庫、1 次租約、rc=0（`evidence/B_systemd_run_audio_journal.txt`）。

## 驗收

| 項目 | 結果 |
| :---- | :---- |
| **B1 ASR 品質** | E2E-3 全片（394 秒、43 句劇本台詞）：**CER 0.0044**（編輯距離 18／4115 字元），WER 0.0069；標準 ≤0.10。參考文字＝`e2e3_script.txt` 台詞去掉說話者、(動作)、*動作* 並正規化。原 H3 clip 級 QC mean\_cer 0.0018 是對各 clip 自己的台詞，基準不同，不能直接比較。 |
| **B2 說話者** | pyannote 3 個標籤，多數決對應 SPEAKER\_02→luca、SPEAKER\_01→alberto、SPEAKER\_00→marta\_test（一對一）；段落層級 **89/97＝91.8%**（只報告，不設門檻）。錯的 8 段主要是 alberto 標籤吃到 luca 2.8 秒、marta 2.2 秒的短句。同一個測試另見：closure 預覽（5.9 秒）只分出 1 個說話者，把 luca／alberto 混在一起。 |
| **B3 時間戳檢索** | `rag-query "I am starving"` → closure 預覽語音 chunk 4.79–5.95 秒，落在實際範圍（clip 2 台詞 2.92–5.54 秒，±1 秒）內，名次 **2**（第 1 名是 inbox 裡我從同一支影片切出的測試音訊，內容與時間戳完全相同；加 `--domain h3_reference` 則是第 1 名）。E2E-3 另挑 3 句：名次 2、1、1，時間戳與 H3 clip QC 推算的實際位置差 \<1 秒（35.46–39.60 vs 實際 35.95–39.47）。全部不重排即達成；重排結果相同。 |
| **B4 關鍵幀檢索** | `rag-query "harbor pier at dawn"` 前 5 筆含 h3\_reference 關鍵幀：不重排名次 3、重排名次 **1**。 |
| **B5 搶佔** | 影片入庫（ASR 階段，ASR 開始後 4 秒送 `img-gen qwen-turbo`）：worker 被搶佔 rc=75（0.39 秒、無 SIGKILL）、img-gen 成功、0 OOM；重跑只補完剩下的（pending 7 筆關鍵幀＋重做被打斷的 ASR，共 108 筆），最終 **1016 列＝1016 個不重複 chunk\_id＝state 1016**，pending 0。更早一次（嵌入階段、接近結束時被搶佔）也 rc=75 且一致，證據在 `evidence/B5_first_real_attempt_embed_phase/`。 |
| **B6 冪等與還原** | 再跑 scan：new 0、0 租約、0.09 秒。inbox 音訊 undo：2/2 檔回原位且 SHA256 與搬移紀錄一致，LanceDB／asr json 同步清除（998 列）；之後我刪除了這兩個測試檔（它們是我從語料切出的）。 |

## 效能

- E2E-3（394 秒音訊）ASR＋說話者分離＋對齊只需 16.4 秒（5080；peak torch VRAM 約 2 GiB）；整個影片入庫（含場景偵測、嵌入）單次租約約 36–88 秒。  
- 全部 82 檔＋影片從零重做：57 秒（0b）。

## 限制與已知事項

- **E2E-3 只切出 6 個場景**（PySceneDetect 只偵測硬切；6.5 分鐘的長片連續拍攝、同場景接續很多），所以每個長場景只有 1 張關鍵幀（時間戳範圍很長，例如 269–394 秒）。要更細的視覺檢索需要加「長場景再切段」規則，這輪沒做（規格只要求場景中間幀）。  
- 說話者標籤是匿名的 `SPEAKER_xx`，跨檔案不一致；B2 的 luca/alberto/marta 是我用劇本多數決事後對應的，不是系統知道。短音訊（closure 5.9 秒）說話者分離不可靠。  
- ASR 只有英文有字詞級對齊；中文等語言目前只有段落級時間戳（需另行下載對齊模型）。  
- B3 的「實際範圍」來自 H3 自己的 clip QC turn 時間（加上各 clip 在成片中的位置推算，含淡入黑場 4 個、每個 1/6 秒），不是人工標註，精度約 ±0.2 秒。  
- 關鍵幀用圖片嵌入，沒有 caption，純文字查詢只靠嵌入模型的圖文對齊（B4 重排後第 1 名，不重排第 3 名）。  
- 與你寫的「M14-3 結束時 982 列」不同：982 含 8 個已移除的測試樣本檔（見 0a 說明）。  
- whisperx 3.7.2 與 pyannote 4.2.0 的版本宣告不相容（見上），升級 whisperx 時要重新驗證。

## H3 對接點

H3 程式與 DB 未改。H3 預覽影片現在能用 `rag-query --domain h3_reference` 以台詞（含時間戳與說話者標籤）與關鍵幀檢索；H3 渲染一進 ComfyUI 佇列，入庫與查詢的 GPU 工作都會被 gpu-lease 讓路（B5 已實測）。h3\_reference 內容明確標為 `test_asset`、非 canonical。