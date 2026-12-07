# H3-3c-2 階段 1c 報告：根治續拍 5 幀潛變量／MP4 座標錯位 Bug ＋ E2E 孤立詞微調

- **日期**：2026-12-06
- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2/`
- **全域開關**：`prompt_compiler` 維持 **`off`**
- **不動紅線**：LoRA、RVC、原始參考音與 `ai-comfyui.service` 皆未動；`ws/patches` **未 push**。

---

## 1. 步驟 1：0 渲染座標錯位鐵證（`evidence/offset_proof.json`）

1. **潛變量 vs MP4 幀數實證**：
   - `flow_3turn_verify`（Episode `c96ec5eb-997f-43e5-a4d4-7af24ec984d5`）Clip 2（`70ff56a7-879a-4548-818e-fdab00e52306`）：`.safetensors` 影片步數 `T = 42`（換算 `17*((42-2)//5)+5 = 141` 幀），canonical MP4 實際總幀數 `136` 幀，**`latent_frames - mp4_frames = 5 == video_context`**。
   - `P4_99601`（Episode `6c0d04cc-44da-433b-bef4-ae44517e93be`）Clip 2（`5bab338b-bd12-4d2d-9749-0708339d0348`）：`T = 42`（`141` 幀）vs canonical MP4 `136` 幀，**`latent_frames - mp4_frames = 5 == video_context`**。
2. **純 CPU（`CUDA_VISIBLE_DEVICES=""`）接點跳動實測（`flow_3turn_verify` Clip 2 對 Clip 3 第 0 幀）**：
   - **舊座標（Clip 2 MP4 frame `123` vs Clip 3 frame `0`）**：`pixel_rmse = 19.3508`、`pixel_mae = 8.4584`、`scene_sim = 0.9863`、`mouth_pairs.s2 = [0.0018, 0.0864]`、**`max_mouth_jump = 0.0845`** -> **`FAIL_JOIN (mouth_jump(0.0845>0.045))`**。
   - **新座標（Clip 2 MP4 frame `118` vs Clip 3 frame `0`）**：`pixel_rmse = 13.8280`、`pixel_mae = 6.1956`、`scene_sim = 0.9912`、`mouth_pairs.s2 = [0.1088, 0.0864]`、**`max_mouth_jump = 0.0224`** -> **`PASS`**。
   - 實證先前接點斷點與假性 `mouth_jump` 皆源自組片多播前文 `C = 5` 幀造成的 `0.208s` 倒帶回彈。

---

## 2. 步驟 2：`h3_3c2_latent_offset_fix` ＋ `h3-join-qc` 更新 ＋ 可逆演練

- **Patch `h3_3c2_latent_offset_fix`（`ws/patches` commit `f36bd39`）**，備份 `/mnt/backup6tb/h3_3c2_latent_offset_fix_h3patch_20261206_011704`：
  1. `latent_trim.py`：新增 `compute_trim_cut_coords`、`read_latent_video_frames`、`probe_mp4_frames`、`resolve_candidate_source_context_frames`；實作 `target_mp4_frame = ceil((speech_out + 0.25) * 24)`、`F_cut_latent` 涵蓋 `target_mp4_frame + source_context_frames`、`F_cut_mp4 = F_cut_latent - source_context_frames`，並以 `latent_frames - mp4_frames` 交叉驗證防呆，寫入 `Candidate.output_metadata_json["trim_metadata"]` 與 trimmed `.safetensors` `__metadata__`。
  2. `candidate_generation.py` / `api/routes/prompt_v3.py`：傳遞並回報 `trim_cut_frames`、`source_context_frames` 與 `trim_cut_mp4_frames`。
  3. `episode_assembly.py`：`_apply_trim_aware_joins` 與 `_resolve_trim_cut_mp4_frames` 改鎖定精準 `trim_cut_mp4_frames / 24.0`，並向下相容舊資料自動以 `trim_cut_frames - (latent_frames - raw_mp4_frames)` 換算。
  4. `turns.py`：新增 `_choose_balanced_split` 與 `_rebalance_orphan_pieces`，防止過長句切出 1–2 詞孤立殘片，同時完整保留劇本原有獨立短句。
  5. `tests/test_h3_3c2_latent_offset_fix.py` & `tests/test_h3_3b5_a1.py`：全套純 CPU 回歸測試 **`78 passed, 1 warning in 9.30s`**。
- **`/mnt/c/ai_tools/agent/h3-join-qc`**（已備份 `.bak_h3_3c2_offset`）：單支片段對比接點改鎖定 `trim_cut_mp4_frames - 1`（並對舊 DB 列以 `.safetensors` 與 MP4 差值自動推算）。實測對舊 Clip 3（`2cf102f2`）直接檢核 `frame_a = 118` 並由 `FAIL_JOIN` 轉為 **`PASS`（`max_mouth_jump = 0.0224`, `scene_sim = 0.9912`）**。
- **Undo 腳本**：[`h3-3c2-phase1-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-phase1-undo.sh) 已納入 `h3_3c2_latent_offset_fix` 並通過 `--rehearse`（`REHEARSAL PASSED`，可乾淨退回 `b5c890a`）。

---

## 3. 步驟 3：0 渲染重組對照 ＋ 3 支新實拍（3/6）＋ E2E-2 復驗

### 3a. 0 渲染重組對照（`evidence/reassembly_offset_comparison.json`）
- **`flow_3turn_offsetfix.mp4`**（`331` frames、`13.7917s` / `13.7910s`、`av_diff_ms = 0.667`）：`h3-join-qc --preview` 由舊版 `FAIL_JOIN (mouth_jump=[0.0005, 0.0794])` 收斂為 **`PASS (mouth_jump=[0.0071, 0.0279])`**，完全消除倒帶回彈。
- **`P4_99601_offsetfix.mp4`**（`658` frames、`27.4163s` / `27.4160s`、`av_diff_ms = 0.341`）：Join 1/2/4/5 全 `PASS`（Join 5 `scene_sim` 由 `0.9495` 提升至 `0.9737`、`mouth_jump=[0.01, 0.0124, 0.0245, 0.0034, 0.0074]`）；Join 3 仍為既有 MediaPipe 背景誤檢 `appeared=['extra_3']`（與座標對齊無關）。
- **`P4_99701_offsetfix.mp4`**（`648` frames、`27.0s` / `27.0s`、`av_diff_ms = 0.0`）：Join 1/2/4/5 全 `PASS`（Join 2 `scene_sim` 升至 `0.9925`、`mouth_jump=0.0014`）；Join 3 因該舊片渲染於 Phase 1c 之前、`F_cut=107` 未含 `+5` 補償導致 `f_cut_mp4=102` 貼近語尾，`mouth_jump = 0.0477` 微超 `0.045`。

### 3b. 全新 3 支同人連講實拍驗證（`evidence/flow_fresh_render_verify.json`）
- 測試 Episode：`ae533f34-d819-489e-9eb5-cd50a780721e`（已 `archived = true`、`h3_test_flag` 已清除、公開 Discord 增幅 **`0`**）。
- **僅消耗 `3 / 6` 次渲染（`0` reroll）**，0 OOM（`mem_available_gib = 34.18 -> 36.42`）：
  - **Clip 1**（`9e018538`，`START/0`）：`speech_out = 3.96s`，`f_cut_latent = 107`，`f_cut_mp4 = 107`，`tail_margin = 0.4983s`，`text/voice/mouth = PASS`。
  - **Clip 2**（`2cc39ef5`，`SPEAKER_FIX/5`）：`speech_out = 4.76s`，`f_cut_latent = 141`，`f_cut_mp4 = 136`，`tail_margin = 0.9067s`，`text/voice/mouth/join = PASS`（單支 `h3-join-qc`: `scene_sim = 0.9897`, `max_mouth_jump = 0.0070`, `frame_a = 106 -> frame_b = 0`）。
  - **Clip 3**（`f27943d9`，`SPEAKER_FIX/5`）：`speech_out = 4.42s`，`f_cut_latent = 124`，`f_cut_mp4 = 119`，`tail_margin = 0.5383s`，`text/voice/mouth/join = PASS`（單支 `h3-join-qc`: `scene_sim = 0.9933`, `max_mouth_jump = 0.0069`, `frame_a = 135 -> frame_b = 0`）。
- **成片 [`flow_3turn_fresh.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/previews_syncfix/flow_3turn_fresh.mp4)**：
  - `frames = 347`、`v_dur_s = 14.4583`、`a_dur_s = 14.458`、**`av_diff_ms = 0.333`**、`max_frame_delta_err_ms = 0.001`。
  - `h3-join-qc --preview`：**`join_verdict = PASS`**（Join 1: `scene_sim = 0.9907`, `max_mouth_jump = 0.0138`, `pixel_rmse = 7.2693`; Join 2: `scene_sim = 0.9780`, `max_mouth_jump = 0.0036`, `pixel_rmse = 7.0493`）。

### 3c. E2E-2 隔離 0 渲染復驗（`evidence/e2e2_dirty_comparison.md` / `evidence/e2e_stage_b_result.json`）
- 以 H3 `.venv` Python 3.12 + `ai-llm q6`（隨後已恢復 **`iq3s`** `n_ctx = 262144`）重跑 E2E-1／E2E-2（0 renders，`discord_delta = 0`）：
  - **E2E-1**：`18` 支 Clip、`max_frames = 141`、`pass = true`、`issues = []`。
  - **E2E-2**：`29` 支 Clip（原 `30` 支）、`max_frames = 141`、`same_scene_5_5 = 27`、`START = 1`、`pass = true`、`issues = []`；先前 `"I worry"` / `"...for three"` / `"days!"` 殘片已平衡為 Clip 5（`"I worry because last time you were \"sure\" we ended up"`）＋ Clip 6（`"in Bruno's basement for three days!"`），無 1–2 詞孤立拆段。
