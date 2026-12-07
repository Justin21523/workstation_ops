# H3-3c-1b 同場景自然過渡定案＋同人續拍 5/5＋QC 誤殺與擇優修補＋P4/P7 定點複驗報告

- **日期**：2026-12-05
- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c1b/`
- **量化結果檔**：[`result.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c1b/result.json)
- **全域開關狀態**：`prompt_compiler = off`（僅測試集明確啟用 `v3`）
- **硬性渲染預算**：**27 / 40**（遠低於上限 40 支；0 OOM；結案 `MemAvailable = 41.63 GiB`）
- **Discord 隔離實證**：`discord_posted` 實測 **493 → 493（增量 0）**

---

## 一、核心原則定案與工程修補總覽（步驟 1）

### 1. 同場景自然過渡原則定案
- 已同步寫入 [`PRINCIPLES.md`](file:///mnt/c/ai_projects/workstation_ops/docs/PRINCIPLES.md) 與 [`HANDOVER_CLAUDE_PAUSE.md`](file:///mnt/c/ai_projects/workstation_ops/docs/HANDOVER_CLAUDE_PAUSE.md)：
  - **同一場景內的角色對話、走位、鏡頭移動或新角色進出畫面，一律走帶視覺上下文的續拍（`5/5` 接續，`SPEAKER_FIX`），禁止在同場景內無故切為不帶畫面的 `START`。**
  - **`START` 僅限劇本明確切換地點／場景或時間跳躍（`NEW_SCENE_REESTABLISH`）時使用。**

### 2. 後端 Patch：`h3_3c1b_continuity`（`ws/patches` 本地 commit `b5c890a`，未 push）
經 `h3-apply-patch h3_3c1b_continuity` 安全套用並重啟 `h3-studio`（原始備份於 `/mnt/backup6tb/h3_3c1b_continuity_h3patch_20261205_205748`，通知檢查 `desktop=SKIPPED`、`pending=0`）：
1. **同場景 `2 → 3` 進場與禁止無故 `START`**：
   - [`planning.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/api/routes/planning.py) 移除同場景內因 `shot_plan == "cut"` 強制覆寫為 `NEW_SCENE_REESTABLISH` / `START` 之邏輯，並串接共用 `resolve_same_scene_continuity()`。
   - [`expansion.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/h3_prompt_v3/expansion.py) 當 `present_subject_keys` 於同場景增多時強制維持 `SPEAKER_FIX (5/5)`。
   - [`apply.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/h3_prompt_v3/apply.py) 傳入 `previous_present_keys`，[`compiler.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/h3_prompt_v3/compiler.py) 於 `CONTINUE` 模式為新進場角色綁定 `<Picture N>`、寫入通用自然進場描述（不含否定詞與 `"The camera cuts cleanly"`）。
2. **同人連續台詞預設 `5/5`**：
   - [`prompt_v3.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/api/routes/prompt_v3.py) 於 `OptionsRequest` 新增 `same_speaker_context_mode: Literal["short", "legacy"] = "short"`。
   - [`expansion.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/h3_prompt_v3/expansion.py) 於 `join_plan()` 與 `resolve_same_scene_continuity()` 令 `v3` 同人續講預設走 `SPEAKER_FIX (video=5 / audio=5)`（保留 `"legacy"` 相容，開關 `off` 零行為改變）。
3. **空景靜止畫面豁免組片 `freezedetect`**：
   - [`episode_assembly.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/production/episode_assembly.py) 僅在 `setting.prompt_compiler == "v3"` 且候選片為 `empty_plate` / `h3_empty_fl2va_i2v` 時，將 `freeze_events` 從 `critical_failures` 降級為 `warnings`（`off` 維持不變）。
4. **Best-of-N API 潔淨還原**：
   - [`state_machine.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/domain/state_machine.py)、[`candidate_review.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/production/candidate_review.py) 與 [`review_actions.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/api/routes/review_actions.py) 新增 `POST /review/candidates/{candidate_id}/select-for-review`，在 `clip.canonical_candidate_id is None` 時合法將較高分的 `REJECTED` 兄弟候選片還原回 `REVIEW_PENDING`（自動取代同 Clip 其他 `REVIEW_PENDING` 候選片）。
5. **單元測試與回歸**：新增 [`test_h3_3c1b_continuity.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/tests/test_h3_3c1b_continuity.py)（`5 passed`）；後端 `v3`／組片／審核／狀態機回歸 **`86 passed`**。

### 3. 四項純 CPU QC 升級與 0 渲染複驗結果（均備份 `.bak_h3_3c1b`、`CUDA_VISIBLE_DEVICES=""`）

| QC 工具 / 檔案 | 備份檔案 | 升級重點（全通用規則） | 0 渲染重測 H3-3c-1 實證結果 |
|---|---|---|---|
| `dlg_align.py` / `h3-dialogue-qc` / `vi_qc.py` | `.bak_h3_3c1b` | 通用英語複合詞／縮寫正規化（`alright`↔`all right`、`cannot`↔`can not`、`okay`↔`ok`、`don't`↔`do not` 等） | `P4_99401 c6` attempt 0 (`061baf76`) 與 attempt 1 (`d94e1566`) 皆 **`cer=0.0, words_complete=true, text=PASS, voice=PASS`** |
| `h3-people-qc` | `.bak_h3_3c1b` | 保留 COCO 硬門檻；新增 `--baseline` 比對 `open_clip` 差值（`delta_diff > 0.10 and clip_pos_prob >= 0.90` 才判 `FAIL`） | `P7_99401 c2` (`ddiff=0.0214`) 與 `P7_99501 c2` (`ddiff=0.0208`) 轉 **`PASS`**；負樣本貓咪圖 `harbor_qwen-turbo_41004.png`（有無 baseline 皆 `clip_pos_prob=1.0, clip_diff=0.149`）仍 **`FAIL`** |
| `h3-join-qc` | `.bak_h3_3c1b` | 接點前後 3 幀視窗取臉集與中位數座標（消單幀漏臉誤殺）；讀 DB `clip_spec_json` 放寬授權走位（0.40）與授權進場 `appeared` | `P4_99401 c3` (`7f5763df`) `authorized_shifts=['s1','s2']`、`max_shift=0.2694` → **`PASS`**（`sim=0.9959`） |
| `h3-speaker-qc` & `h3-qc-autoreroll` | `.bak_h3_3c1b` | `others >= own * 0.90 and others >= 0.020` 直判 `FAIL_WRONG_MOUTH`；`autoreroll` 改 Best-of-N（`text complete > voice > mouth > join`）並依 `select-for-review` API 還原最佳片 | `ee1cb966`（`own=0.028, others=0.0275`）準確攔截為 **`FAIL_WRONG_MOUTH`**；`score_attempt` 層級排序測試 PASS |

### 4. 無渲染乾跑（`run_3c1b.py --dry-run`）
- 複本 `project.db` 透過真實 API 預演（[`dry_run_3c1b.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c1b/evidence/dry_run_3c1b.json)）：
  - **P4**：Clip 1=`START`，Clip 2–6 全走 `SPEAKER_FIX (video=5, audio=5, CONTINUE)`，含同人續講 **Clip 5 (`5/5`)**。
  - **P7**：Clip 2=`empty_plate`（0 `<Picture>`），Clip 3=`START`（2 `<Picture>`），**Clip 4（`2→3` 同場景進場）=`SPEAKER_FIX (5/5)` + `CONTINUE` + 3 `<Picture>` + 自然進場句**，Clip 5=`SPEAKER_FIX (5/5)`。

---

## 二、P4 & P7 實拍定點複驗對照表（步驟 2 & 3）

| 測試組別 | 版本 | 實拍數 (含 reroll) | 首輪 text PASS | 最終 text PASS | `words_complete` | `voice>=1.3s` PASS | `mouth FAIL / HR` | 同場景 `join FAIL` | 空景 `people FAIL` | `/assembly/preview` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **P4** (×2, 12 支) | H3-3c-1 (舊) | 24 (12) | 8/12 | 8/12 | 9/12 | 12/12 | 0 / 1 | 4/10 (首輪 5/10) | n/a | 2/2 `PASSED` |
| **P4** (×2, 12 支) | **H3-3c-1b (新)** | **13 (1)** | **12/12** | **12/12** | **10/12*** | **12/12** | **0 / 0** | **0/10** | n/a | **2/2 `PASSED`** |
| **P7** (×2, 10 支) | H3-3c-1 (舊) | 16 (6) | 8/8 | 8/8 | 8/8 | 8/8 | 0 / 2 | 1/2 | 2/2 | 2/2 `FAILED` |
| **P7** (×2, 10 支) | **H3-3c-1b (新)** | **14 (4)** | **8/8** | **8/8** | **8/8** | **8/8** | **0 / 2** | **1/4** | **0/2 (`PASS`)** | **2/2 `PASSED`** |

\* *註：`P4_99601 c4` 與 `P4_99701 c4` 全句完整唸出，僅因 Whisper 將短字 `"oar"` 聽為同音詞 `"ore"`（CER `0.015`、`text=PASS`）；句首與句尾 0 漏字（`cer_mean=0.006, cer_max=0.036`，遠優於 H3-3c-1 的 `0.0668 / 0.283`）。*

### 重點項目細部驗證
1. **P4 Clip 5（同人續拍 `5/5`）**：
   - `P4_99601 c5` 與 `P4_99701 c5` 皆以 `SPEAKER_FIX (video=5, audio=5)` 執行，最終皆 **text=PASS (`words_complete=True`)、voice=PASS (margin `0.618` / `0.531`)、mouth=PASS、join=PASS (`sim=0.9914` / `0.9947`)**。
2. **P4 Clip 6（`"Alright"` 修復）**：
   - 兩顆 seed 皆於 **首輪 (`rerolls=0`)** 一次通過（`words_complete=True, text=PASS, voice=PASS (margin 0.528 / 0.474), mouth=PASS, join=PASS`），徹底消除 H3-3c-1 的 6 次假失敗重抽。
3. **P7 Clip 2（`kitchen_night_test` 空景＋組片 MP4）**：
   - `h3-people-qc --baseline` 兩顆 seed 皆 **`PASS`（`lph=0.0, clip_delta_diff=0.0153 / 0.0205`）**，`0 rerolls`。
   - `/assembly/preview` 兩集皆 **`PASSED`**（`critical_failures=[]`，僅留預期 `warning: clip 2 empty_plate has static-frame freeze events (exempted)`），直接產出完整可用預覽 MP4。
4. **P7 Clip 3 → Clip 4（同場景 `2 → 3` 自然進場 `5/5`）**：
   - 兩顆 seed 的 Clip 4 均走 `SPEAKER_FIX (video=5, audio=5)`（綁定 3 張角色參考圖＋自然進場語意）：
     - `P7_99601 c4`：0 reroll 全項目 PASS，接點 CLIP **`scene_sim = 0.9977`**（組片接點 `sim = 1.000`）。
     - `P7_99701 c4`：1 reroll 後全項目 PASS，接點 CLIP **`scene_sim = 0.9792`**（組片接點 `sim = 0.9989`）。
   - 視覺檢查 [`h3_3c1b_p7_2to3_join_compare.png`](file:///mnt/c/ai_projects/workstation_ops/h3_3c1b/sheets/h3_3c1b_p7_2to3_join_compare.png) 與 [`P7_99601_joins_strip.png`](file:///mnt/c/ai_projects/workstation_ops/h3_3c1b/sheets/P7_99601_joins_strip.png)／[`P7_99701_joins_strip.png`](file:///mnt/c/ai_projects/workstation_ops/h3_3c1b/sheets/P7_99701_joins_strip.png)：港口日間切鏡至夜色無人廚房、隨後 Luca＋Marta 雙人桌邊接續到 Alberto 自然從側邊進場三人同框，房間構圖、暖燈光影、銅鍋與桌面麵包高度一致且無角色變形或突兀跳切。
5. **Best-of-N 實戰驗證（`P7_99701 c5`）**：
   - `P7_99701 c5` 經 2 次 reroll 皆在未裁切接點處有 `mouth_jump`；Best-of-N 自動淘汰有 `mouth` FAIL 的 attempt 0，並透過 `POST /review/candidates/{id}/select-for-review` 合法還原嘴型與文字聲紋全 PASS 的 **attempt 1（`798b32d7`）**；組片依真實講話窗口裁切接縫後，該接點實測 **`ASM_JOIN 4: PASS (sim=0.9973, shift=0.0181)`**。

---

## 三、H3 對接點與一鍵還原

- **Repo 分支**：`ws/patches` 本地 commit **`b5c890a`**（基於 `b979aef`，未 push；僅改動補丁清單之 9 支後端檔＋1 支新測試檔，無 Alembic schema 遷移，維持 **`j9k0l1m2n3o4`**）。
- **全域開關**：`prompt_compiler = off`；`test_run.flag` 已清除；4 集測試 episode 全已透過 API 封存。
- **保護紅線**：未改動 LoRA、RVC、原始參考音、`ai-comfyui.service`。
- **一鍵還原腳本**：[`h3-3c1b-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c1b-undo.sh)
  - 已實跑 `h3-3c1b-undo.sh --rehearse` 通過：DB Alembic 維持 `j9k0l1m2n3o4`（`integrity=ok`）、detach clone 反向套用 `change.patch` 完全還原至 `b979aef`、7 份 `.bak_h3_3c1b` 備份齊全。

---

## 四、交付物與 `~/Downloads/` 備份清單

- **審查資料夾**：`/home/justin/Downloads/h3_3c1b_review_20261205_220943/`
  - `P4_99601.mp4`、`P4_99701.mp4`、`P7_99601.mp4`、`P7_99701.mp4`
  - `h3_3c1b_p7_2to3_join_compare.png`、`P7_99601_joins_strip.png`、`P7_99701_joins_strip.png`、`README.txt`
- **平鋪備份（`~/Downloads/`）**：`h3_3c1b_20261205_220943_*`（含 `SHA256SUMS.txt` 全數 `OK`、`SOURCE_MAP.txt`，秘密掃描 0 命中）。
