# H3-3c-2 階段 2B（E2E-3｜6.5 分鐘完整長片端到端總驗收報告）

- **日期**：2026-12-06
- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2_final/`
- **測試 Episode（已封存）**：`918ee7f0-e1e1-4220-b38b-e6faa4bc2c15`（標題：`H3-3c-2 Stage2B E2E3 Full 6min`，共 `95` 支 Clip）
- **`ws/patches` 新增本機 commit（未 push，起自 `fb11021`）**：
  - `1f11298`（`h3_3c2_2b_ingest_tokens`）：[`script_ingestion.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/script_ingestion.py) `max_tokens` 由 `8192` 提升至 `16384`，解決長片 3 幕劇本 `q6` JSON 截斷問題。
  - `33630c5`（`h3_3c2_2b_turns_wordsplit`）：[`turns.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/h3_prompt_v3/turns.py) 於 `max_total_frames` 預算模式下允許無連接詞／標點但附帶語氣詞的單句退回 `_split_by_words()` 安全切分。
  - `d75088a`（`h3_3c2_2b_script_cam_empty`）：[`dirty_script_sanitizer.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/dirty_script_sanitizer.py) 與 [`script_ingestion.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/script_ingestion.py) 保留顯式 `present_subject_keys=[]` 空景（含 placeholder binding + empty_scene 檢查）、空景接人物開場改 `START + dissolve`，並依全域鏡頭索引輪替 6 種景別／運鏡。
- **系統與隔離狀態**：全域 `prompt_compiler` 維持 **`off`**（僅本輪測試 Episode 開啟 `v3`）、`ai-llm` 已切回 **`iq3s`**、`hermes-gateway = active`、`h3_test_flag` 已清除、**公開 Discord 外洩 `0` 則**（`discord_before=531` → `discord_after=531`）、`oom_count = 0`。

---

## 1. 步驟 0：0 渲染數字詞正規化前置防呆

- **修改檔案**：[`dlg_align.py`](file:///mnt/c/ai_tools/agent/dlg_align.py)（原檔已備份為 [`dlg_align.py.bak_h3_3c2_2b`](file:///mnt/c/ai_tools/agent/dlg_align.py.bak_h3_3c2_2b)）
- **通用擴充**：新增 `0–100` 英文基數詞與序數詞雙向正規化（`_normalize_number_tokens()`，例如 `twenty ↔ 20`、`three ↔ 3`、`first ↔ 1st`、`forty ↔ 40`）。
- **零渲染驗證（[`step0_number_norm_verify.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/evidence/step0_number_norm_verify.json)，`CUDA_VISIBLE_DEVICES=""`）**：
  - 15 項單元等價案例全數通過（`15/15`）。
  - 複測階段 2A E2E-2 Clip #3（`d0625621` / `"twenty minutes."` vs Whisper `"20 minutes."`）：原 `FAIL_TAIL_DROP (cer=0.12)` 轉為 **`PASS (cer=0.0, head_missing=[], tail_missing=[])`**。
  - 全掃階段 2A 48 支對話片：**`0` 退步**（E2E-2 Clip #9 同步優化 `0.02 → 0.017`）。

---

## 2. 步驟 1–2：劇本設計、`q6` 規劃與空景底圖驗證

- **劇本（[`e2e3_script.txt`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/evidence/e2e3_script.txt)）**：`877` 個台詞詞 / `43` 輪對話，涵蓋 3 幕不同場景與光線、2 段 `[EMPTY ESTABLISHING SHOT]`、2 人（`s1`/`s2`）與 3 人（`s1`/`s2`/`s3`）同框對話、`"Silenzio, Bruno!"`、語氣詞 `*laughs*`／`*sighs*` 與 Alberto 的 40 年碼頭尊嚴情感獨白。
- **`q6` 規劃乾跑／建單（均 `validation_issues == []`，完成後立即切回 `iq3s`）**：展開 **`95` 支 Clip**（預估 `461.75s`、最大 `141` 幀、Clip #1 與 #33 為空景且 #2/#34 為 `START`）。
- **空景底圖生成與純 CPU `h3-people-qc` 驗證（[`empty_plates.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/evidence/empty_plates.json)）**：
  - `harbor_stone_pier_dawn`（`img-gen qwen-turbo`, `seed=619211`）：`verdict=PASS` (`largest_person_height=0.0`) → 註冊鎖定 Reference `cdfe6a80-8ee5-40bd-a381-b1628fda8c62`。
  - `lighthouse_cliffside_steps_afternoon`（`img-gen qwen-turbo`, `seed=612275`）：`verdict=PASS` (`largest_person_height=0.0`) → 註冊鎖定 Reference `5b01d5d6-3df1-4112-b393-2e46fc8d6370`。
  - **非商用元件紀錄**：`Qwen-Image-2.1 (img-gen --engine qwen-turbo)` 列入 [`result.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/result.json) `noncommercial_components`。

---

## 3. 步驟 3–4：95 支實拍量化驗收與誠實盤點

| 驗收指標 | E2E-3 實測結果 | 目標門檻 | 備註 |
|---|---|---|---|
| **成片實際片長 / 總幀數** | **`394.2913 秒`（6 分 34.3 秒 / `9,463` 幀）** | `>= 360.0s` | **通過**（含 3 幕完整推進） |
| **組片狀態 / 音畫同步差** | `assembly_passed = True`、`critical = []`、**`av_diff = +0.341 ms`** | `<= 15 ms` | **通過** |
| **逐幀間隔異常（> 5ms）** | **`0`** 處（最大誤差 `0.326 ms`） | `0` | **通過** |
| **總渲染次數 / OOM / 通知** | **`141 / 160`**（含 `46` 次重抽，剩 `19` 餘裕）、`OOM = 0`、`discord_delta = 0` | `<= 160`, `0`, `0` | **通過** |
| **CER（93 支說話 Clip）** | **平均 `0.0018`、最大 `0.061`、`<= 0.10` 為 `93/93 (100%)`** | `<= 0.10` | **通過** |
| **逐字完整 / 語音文字 QC** | `words_complete = 91/93`（`text: 90 PASS, 1 FAIL_HEAD_DROP (#38), 1 FAIL_TAIL_DROP (#53), 1 FAIL_EXTRA_SPEECH (#32)`） | `>= 90%` | **誠實列報 3 筆殘餘邊界** |
| **3 人聲紋 QC** | **`0 FAIL`**（`81 PASS / 12 human_review`；`luca 33/9`、`alberto 37/2`、`marta_test 19/2`） | `0 FAIL` | **3 角色聲紋 100% 無串音** |
| **嘴型歸屬 QC** | `62 PASS` / `28 human_review` / **`3 FAIL_WRONG_MOUTH`（#6, #14, #57）** | 誠實盤點 | Best-of-N 各試 3 次擇優 |
| **空景無人 QC（`h3-people-qc`）** | Clip #1 `WARN (largest=0.042 < 0.15)`、Clip #33 `PASS (0.0)`；**`0` 近景人物誤入** | `0 FAIL` | **通過** |
| **景別／角度／運鏡覆蓋** | **6 景別**（`wide:15, medium:17, medium_wide:23, medium_close_up:13, ots:11, close_up:16`）、**3 角度**（`eye_level:69, low_angle:14, ots:12`）、**9 運鏡**（`static:25, pull_out:15, tilt_up:14, push_in:12, orbit_left:12, pan_right:7, gentle_handheld:5, tracking:3, pan_left:2`） | `>=5` 景別／`>=6` 運鏡 | **通過** |
| **`blackdetect` / 跨場轉場** | `4` 處預期 `fade_black` 黑幕停頓（均精確 `4f / 0.208s`，含前後緩衝 `+0.527..0.550s` / `+0.800s`），`0` 非預期黑屏 | 無非預期黑畫面 | **通過** |
| **同場接點 `h3-join-qc`** | 單支：`76 PASS / 14 FAIL_JOIN`；成片 `--preview`：**`74 / 90 PASS (82.2%)`**（`16 FAIL_JOIN` 全因邊界 `mouth_jump` 8 筆與瞬間 `cast_change` 8 筆，`scene_sim` 全達 `0.9356–0.9831`） | 誠實量化 | 全片無換場瞬移誤觸 |

---

## 4. 交付檔案、一鍵還原與待 Justin 核准啟用指令

- **6 分鐘成片與分鏡總覽圖**：
  - 成片：[`E2E3_6min_preview.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/previews/E2E3_6min_preview.mp4)
  - 20 格三幕分鏡圖：[`e2e3_storyboard_sheet.png`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/evidence/e2e3_storyboard_sheet.png)
  - 量化 JSON：[`result.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/result.json)
- **一鍵還原腳本（`--rehearse` 已通過）**：[`h3-3c2-final-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-final-undo.sh)（可乾淨反向還原階段 2B 3 筆 patch 至 `fb11021` 並復原 `dlg_align.py.bak_h3_3c2_2b`）。
- **全域切換指令（待 Justin 實看 6 分鐘成片並確認核准後再執行；目前維持 `off`）**：
  - 開啟全域 `v3`：在 `/etc/h3-studio/h3-studio.env` 加入或設為 `H3_STUDIO_PROMPT_COMPILER=v3` 後執行 `sudo systemctl restart h3-studio`。
  - 退回關閉：改為 `H3_STUDIO_PROMPT_COMPILER=off` 後執行 `sudo systemctl restart h3-studio`。
