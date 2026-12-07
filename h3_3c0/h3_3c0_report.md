# H3-3c0 執行驗收報告：2 項即時補丁＋第三角色 `marta_test`＋測試場景基準＋藍圖同步

- **日期**：2026-12-05
- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c0/`
- **全域開關**：`prompt_compiler` 維持 **`off`**
- **H3 影片渲染消耗**：**0 支**（本輪僅跑 `img-gen` 靜態圖板與純 CPU TTS／QC／`voice-intake`／pytest）
- **安全紅線**：完全未碰 LoRA、RVC、原始參考音與 `ai-comfyui.service` 正式 unit；所有 CPU QC 與 `voice-intake` 均設定 `CUDA_VISIBLE_DEVICES=""`。

---

## 1. 補丁 1a：收緊 `h3-speaker-qc` 嘴型判定（修補 B 動嘴出 A 聲漏網）

### 根因與修正
- **根因**：H3-3b5 `D1_99201` clip 4（candidate `f97ef1bd-718d-48ec-9c6d-6e39a6b301b5`）預期說話者為 `s1`，實測 `own=0.00852`、`others=0.0263`（他人 `s2` 嘴動超過預期說話者 3 倍）。舊規則在 `own >= 0.006` 且小於 `others * 1.35` 時一概落入 `human_review`，未觸發 autoreroll。
- **備份與修補**：已先備份 `/mnt/c/ai_tools/agent/h3-speaker-qc.bak_h3_3c0`，並於通用分支邏輯新增條件：當 `others >= own * 1.5 and others >= 0.015` 時直接判 **`FAIL_WRONG_MOUTH`**（支援任意人數，不鎖死特定角色或集別）。

### H3-3b5 `state_c.json` 28 支對話片段重跑混淆表（純 CPU、不重渲染）
| 舊判定 → 新判定 | 筆數 | 說明 |
|---|---:|---|
| `PASS -> PASS` | **26** | 原本 26 支通過片段 **0 誤殺** |
| `human_review -> FAIL_WRONG_MOUTH` | **1** | 精準抓出 `D1_99201` c4（`f97ef1bd`, `own=0.00852, others=0.0263`） |
| `human_review -> human_review` | **1** | `D3_99202` c3（`702a04cd`, `own=0.02554, others=0.02032`）預期者動幅較大，保留人工覆核 |
| **總計** | **28** | 證據檔：`evidence/speaker_qc_rerun_28.json` |

---

## 2. 補丁 1b：堵死 Discord `#announcements` 測試洗版漏洞

### 資料庫外洩稽核與雙重根因
查詢線上 `project.db` 的 `notification_events`：全部歷史共送出 **422** 則帶有 `discord_message_id` 的公開通知，其中 UTC `2026-12-05` 當日外洩 **189** 則（`QC_COMPLETE`: 54、`QC_QUEUED`: 53、`REVIEW_PENDING`: 53、`ASSEMBLY_COMPLETE`: 14、`ASSEMBLY_FAILED`: 12、`OPERATIONAL_TEST`: 3）。根因有二：
1. **`notification_channels.py` 與 `assembly.py` 漏洞**：當 `test_run.flag` 的 `clip_ids` 非空時，`is_test_run` 只比對 `clip_ids`；但集別組片通知（`ASSEMBLY_FAILED`、`ASSEMBLY_COMPLETE`）的 `clip_id = None`（`"" not in clip_ids -> False`），且 `assembly.py` 建立事件時未帶入 `episode_id`。
2. **`h3_test_flag.py` 覆寫與跨重啟失憶**：舊版每次只覆寫單一 `clip_id` 且無累積，換支或重啟後延遲重送（dispatcher replay）時 `test_run.flag` 已失效／指往別支，導致舊測試事件直接打進 `#announcements`。

### 修補與實證
- **H3 Patch `h3_3c0_test_guard`（本機 `ws/patches` commit `7d2f21a`，未 push；備份 `/mnt/backup6tb/h3_3c0_test_guard_h3patch_20261205_165301`）**：
  - `backend/src/h3_studio/api/routes/assembly.py`：補傳 `project_id` 與 `episode_id`。
  - `backend/src/h3_studio/notification_channels.py`：`is_test_run` 同時檢查 `clip_ids` 與 `episode_ids`。
  - `backend/src/h3_studio/notifications.py`：`enqueue_notification` 入列當下自動補齊 `episode_id`，只要命中 `is_test_run`、已封存 episode 或 `episode.settings_json["test_run"]`，立即永久寫入 `target_json["test_run"] = true`（重啟後仍永不解封）。
  - 新增單元測試 `backend/tests/test_h3_3c0_test_guard.py`。
- **工具升級**：`/mnt/c/ai_tools/ops/acceptance/h3_test_flag.py`（備份 `.bak_h3_3c0`）支援累積式 `episode_ids`＋`clip_ids`（`append=True`），`/mnt/c/ai_projects/workstation_ops/h3_3b5/scripts/run_bench.py` 同步改用。
- **實測結果**：後端回歸測試 passed；Live API 建立暫時測試 episode（`7bd52eb0-baa4-498d-a2c2-2b93c33571b7`）觸發 `POST /review/episodes/{eid}/assembly/preview`（回傳 `201 FAILED` 寫入 `ASSEMBLY_FAILED`），實測 `target_json["test_run"] == true` 且無 `discord_message_id`，公開 Discord 送出總數維持 **422 → 422（增量 0）**，測試 episode 已隨即封存。

---

## 3. 測試場景基準（`harbor_test`＋`kitchen_night_test`）與泛用性驗證

- **補強 `h3-people-qc`**：備份 `.bak_h3_3c0` 後於 `NEG_PROMPTS` 加入通用室內無人描述 `"an empty indoor room interior with furniture and props and nobody present"`，避免無人廚房因未明列室內詞而誤觸 `cartoon character` 負向高分；驗證 H3-3b4/3b5 圖組判定 0 回歸。
- **夜景廚房板（`kitchen_night`）生成與挑選**：`qwen-turbo`（`1344x768`, seeds `53101..53104`）生成 4 張，CPU `h3-people-qc` 檢核後 **`[4] kitchen_night_qwen-turbo_53104.png`** 獲 **`PASS`**（`coco=0.000, clip_pos=0.8998, clip_diff=+0.0220`）。2×2 總表已存 `~/Downloads/h3_3c0_kitchen_plates.jpg` 並目視確認無人物。
- **API 註冊**：已註冊 `harbor_test`（沿用 `harbor_empty_plate_53005` `352a6369-3608-43d2-91e5-381d85e79ad4`）與 `kitchen_night_test`（鎖定 `162fcd27-1dbb-44de-aefa-0dac2a3ff19d`），`test_scene_registry_generic.py` 實測新增／覆蓋／查詢／清理泛用通過（`1 passed`）。

---

## 4. 第三角色 `marta_test`（純開源、標記 `test_asset`）＋3 人聲紋名單校準

### 既有主角外觀文字核對
- 目視檢查 `luca_img.v1.png` 與 `alberto_img.v1.png`，與 `prompt-registry` 現有描述（捲髮棕色眼＋淡藍格紋襯衫；棕色小帽＋黃色細條紋背心）一致，無需修改。

### `marta_test` 外觀板與授權
- 生成 8 張全身照（`flux`×4 + `qwen-turbo`×4，`768x1280`, seeds `53201..53204`），純 CPU 單人正面 QC **8/8 PASS**（總表 `~/Downloads/h3_3c0_marta_plates.jpg`）。
- 挑選並目視確認 **`[2] marta_flux_53202.png`**（1 臉、`h=0.232`、`yaw_asym=0.017`、與 Luca/Alberto 外觀相似度 `0.444`/`0.411` 分離度佳），鎖定上傳為 `marta_test_img`（`ac8c916a-2556-476c-b0fb-735f4858041d`，notes 明確標註 `test_asset ..., never canonical`），綁定為 `s3`（`marta_test`）。
- 圖板模型授權：`FLUX 3 Klein int8`（`flux3-image-klein-int8-convrot.safetensors` ＋ `qwen3vl_4b_int8_convrot.safetensors` ＋ `flux2-vae.safetensors`，open-weights；廚房板 `kitchen_night_qwen-turbo_53104.png` 使用之 `Qwen-Image-2.1` 已依 `img-gen` 規範列入 `noncommercial_components`）。

### 開源語音準備與 `voice-intake`（純 CPU）
- 主機未安裝 `espeak-ng`，改採用本機純字元輸入之 Coqui TTS **`tts_models/en/ljspeech/tacotron2-DDC`**＋**`vocoder_models/en/ljspeech/hifigan_v2`**（軟體 Apache-2.0，LJSpeech 資料集 CC0／Public Domain）於純 CPU 合成 5 句自然英語對白並以 `librosa` 降 1.5 半音（`marta_tts_warm50s.wav`，`32000Hz` PCM_16，`28.38s`）。
- 執行純 CPU `voice-intake marta_test ... --project 06e7950c-0690-4853-9da3-74474b101ff0`，產出 `marta_test_generation_v001.wav`（`8.41s`, sha256 `e5608cf4b169a582d5463542062d15e0d2d4b3ee446d616a92b65bee305c4a61`），實聽清晰自然無雜訊；註冊為 H3 Voice Profile `v1` **`grade A`**（`snr_db=39.8`, `pitch_hz=186.0`, `split_half_similarity=0.89`, `warnings=[]`），ref `3db76200-50b8-45e7-b68f-1a94910f7152` 已綁定至 `s3.derived_audio_reference_id`。

### 3 人聲紋名單（`alberto`, `luca`, `marta_test`）區分度實測矩陣
- 重新校準門檻（`roster.json`，16 genuine / 32 impostor 樣本）：
  - **`margin_threshold`**：**`0.181`**（2 人時為 `0.186`）
  - **`genuine_margin_p5`**：**`0.362`**；**`impostor_margin_max`**：**`-0.33`**（安全間距達 `0.66` 以上）
  - 各角色 genuine margin（min / median）與群內片段對中心餘弦中位數：
    - `alberto`（5 segs）：`0.33 / 0.424`，群內餘弦中位數 `0.7856`
    - `luca`（7 segs）：`0.424 / 0.559`，群內餘弦中位數 `0.8175`
    - `marta_test`（4 segs）：`0.552 / 0.615`，群內餘弦中位數 `0.8484`（`split_half_similarity = 0.89`）

| Centroid Cosine | `luca` | `alberto` | `marta_test` |
|---|---:|---:|---:|
| **`luca`** | 1.0000（群內中位 `0.8175`） | `0.2471` | **`0.0539`** |
| **`alberto`** | `0.2471` | 1.0000（群內中位 `0.7856`） | **`0.1195`** |
| **`marta_test`** | **`0.0539`** | **`0.1195`** | 1.0000（群內中位 `0.8484`） |

`marta_test` 與兩位男孩主角的跨角色餘弦僅 `0.0539` 與 `0.1195`，遠低於自身群內一致性（`0.8484`／`0.89`）。

---

## 5. 藍圖與架構決策同步
已同步寫入 `PRINCIPLES.md`、`CURRENT_STATE.md` 與 `HANDOVER_CLAUDE_PAUSE.md`：
1. **H3 核心穩定順序**：**H3-3c0 → H3-3c-1（多人／換場／運鏡動作壓測）→ H3-3c-2（Cydonia 端到端與長片驗收）**，完成後立即回原主線開發 **M14～4-E 基礎建設**。
2. **Studio 大改時程**：H3 Production Studio 完整 UI 重構、RAG／Agents 主動分析素材、雙向審查同步，列為 **M14～4-E 基礎完成後再單獨開專題大改**（動手前須先專屬 Deep Research）。
3. **Discord 與多 Agent 分工**：改採 **Hermes 總協調＋各專屬獨立 App Bot**（含未來獨立 `Minimax H3 Notifier` 接管 H3 通知、OpenClaw 沙盒、Elio Bot 語音、未來 3D／遊戲專屬 Agent App），每個重大專屬 App 以獨立 Notebook 分門管理。

---

## 6. H3 對接點
- **Git / Patch 狀態**：`/mnt/c/ai_projects/minimax-h3-comfyui` 位於本機 `ws/patches`，HEAD **`7d2f21a`**（`h3-patch h3_3c0_test_guard`，未 push），未動 `main` 或遠端。
- **資料庫狀態**：未進行 DB schema 遷移，Alembic 維持 **`j9k0l1m2n3o4`**；線上所有暫時測試 episode 已封存，`h3_test_flag` 已清除。
- **還原機制**：`/mnt/c/ai_tools/agent/h3-3c0-undo.sh --rehearse` 已演練通過（快照 `integrity=ok`、反向套用 `h3_3c0_test_guard` 精準還原至 `a7929eb`、確認 3 個 `.bak_h3_3c0` 工具備份檔齊全）。
