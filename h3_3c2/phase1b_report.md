# H3-3c-2 階段 1b 報告：尾音防切斷＋接點流暢微修＋E2E 劇本展開 3 漏洞修補

- **日期**：2026-12-06
- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2/`
- **全域開關**：`prompt_compiler` 維持 **`off`**
- **不動紅線**：LoRA、RVC、原始參考音與 `ai-comfyui.service` 皆未動；`ws/patches` **未 push**。

---

## 1. 步驟 1：尾音切斷與接點微卡頓顯微診斷 ＋ `h3_3c2_flow_fix`

### 1a. 0 渲染顯微診斷（`evidence/flow_diagnosis.json`）
針對階段 1 四支 `_syncfix.mp4` 逐接點檢查 `speech_out_s`、`trim_cut_frames_F_cut` / `F_cut_sec`、`fcut_tail_margin_s`、`assembled_tail_margin_s` 與 `framemd5` 重複幀：

1. **尾音切斷主因實證**：原本 `TRIM_TAIL_PAD_SEC = 0.04` 使 5 支片段的 `fcut_tail_margin_s < 0.20s`（組片或裁切點直接逼近甚至貼近最後音節）：
   - `P4_99601` clip 5：`speech_out_s = 3.7`，`F_cut = 90`（`3.75s`），`fcut_tail_margin_s = 0.05s`，`assembled_tail_margin_s = 0.05s`
   - `P7_99601` clip 1：`speech_out_s = 3.0`，`F_cut = 73`（`3.0417s`），`fcut_tail_margin_s = 0.0417s`，`assembled_tail_margin_s = 0.375s`
   - `P7_99701` clip 1：`speech_out_s = 2.9`，`F_cut = 73`（`3.0417s`），`fcut_tail_margin_s = 0.1417s`，`assembled_tail_margin_s = 0.35s`
   - `P7_99701` clip 4：`speech_out_s = 3.66`，`F_cut = 90`（`3.75s`），`fcut_tail_margin_s = 0.09s`，`assembled_tail_margin_s = 0.09s`
   - `P7_99701` clip 5：`speech_out_s = 2.9`，`F_cut = 73`（`3.0417s`），`fcut_tail_margin_s = 0.1417s`，`assembled_tail_margin_s = 0.35s`
2. **接點重複幀實證**：
   - `P4_99601`：`exact_dup_frame_indices = []`
   - `P4_99701`：`exact_dup_frame_indices = []`
   - `P7_99601`：`exact_dup_frame_indices = [189, 190, 191, 192, 193]`（全數位於靜態空景 Clip 2 內部，對話接點 `0` 重複幀）
   - `P7_99701`：`exact_dup_frame_indices = [198, 199, 200, 201]`（全數位於靜態空景 Clip 2 內部，對話接點 `0` 重複幀）
   - 顯示接點生硬並非重複幀造成，而是 `(1) 0.04s 尾音過短` ＋ `(2) 同場景連續獨白末端被強制寫入閉嘴靜止句（closes lips / at rest with mouths closed）導致每段強制停頓` ＋ `(3) 線性音訊 crossfade 能量凹陷`。

### 1b. Patch `h3_3c2_flow_fix`（`ws/patches` commit `304bee7`）
- 備份：`/mnt/backup6tb/h3_3c2_flow_fix_h3patch_20261206_001741`
- 核心修改（通用規則，無特例寫死）：
  1. `latent_trim.py`：`TRIM_TAIL_PAD_SEC` 由 `0.04` 提升為 `0.25`（確保語尾至少保留 ~6 幀呼吸餘裕）。
  2. `schemas.py` / `compiler.py` / `coverage.py` / `apply.py` / `turns.py` / `planning.py`：新增通用欄位 `continuation_next_same_speaker`，於同場景同說話者連續發言未結束前改寫為 speaking momentum 延續描述，移除強制閉嘴停頓語句。
  3. `episode_assembly.py`：`acrossfade` 改為等功率曲線 `c1=qsin:c2=qsin`，避免接點音量凹陷。
- 單元測試：`tests/test_h3_3c2_flow_fix.py`（套用當下 `3 passed`）。

### 1c. 小規模 3 支同人連續獨白實拍驗證（`evidence/flow_render_verify.json`）
- 測試 Episode：`c96ec5eb-997f-43e5-a4d4-7af24ec984d5`（已 `archived = true`、`h3_test_flag` 已清除、公開 Discord 增幅 `0`；另含最初修正測試腳本 `character_states` 格式前的 1 次早期 orphan 渲染 `ce3f5b9f` on archived `9c71be79`）。
- 本 Episode 消耗 `7` 次 ComfyUI 渲染（0 OOM，`mem_available_gib = 36.72`）：
  - **Clip 1**（`ab8baa06-a6b0-42e1-aada-3b95d47dce3a`）：`speech_out = 3.9s`，`f_cut = 107`（`4.4583s`），`tail_margin_s = 0.5583s`，`rerolls = 0`，QC `PASS`。
  - **Clip 2**（`70ff56a7-879a-4548-818e-fdab00e52306`）：`speech_out = 4.9s`，`f_cut = 124`（`5.1667s`），`tail_margin_s = 0.2667s`，`rerolls = 2`，QC `PASS`。
  - **Clip 3**（`2cf102f2-4643-455e-9748-f3d9626b2121`，best-of-N）：`speech_out = 4.46s`，`f_cut = 124`（`5.1667s`），`tail_margin_s = 0.7067s`，`rerolls = 2`，`text/voice/mouth = PASS`；因 Clip 2 帶入自然開口延續（speaking momentum），外掛 `h3-join-qc` 舊閾值 `0.045` 標記 `mouth_jump(0.0845)`（列為階段 2 是否調校 `h3-join-qc` momentum 豁免的觀察項目）。
- 組片實測 `/mnt/c/ai_projects/workstation_ops/h3_3c2/previews_syncfix/flow_3turn_verify.mp4`：
  - `frames = 336`、`v_dur_s = 14.0`、`a_dur_s = 14.0`、`av_diff_ms = 0.0`、`max_frame_delta_err_ms = 0.001`。
  - 三支片段 `tail_margin_s` 全數 `>= 0.2667s`（`0.5583s / 0.2667s / 0.7067s`），徹底消除 `< 0.20s` 尾音截斷風險。

---

## 2. 步驟 2：E2E 劇本展開 3 漏洞修補 ＋ `h3_3c2_e2e_polish`

### 2a. Patch `h3_3c2_e2e_polish`（`ws/patches` commit `5e75220`）
- 備份：`/mnt/backup6tb/h3_3c2_e2e_polish_h3patch_20261206_004044`
- 修補內容：
  1. **總幀數上限納入 context 預算（修正 `158` / `175` 爆幀）**：`expand_spec` 納入 `context_frames = 5, max_total_frames = 141`，並改為優先於句末或合適子句切換，避免超過 `141` 總幀預算。
  2. **Beat／Scene Trigger 動作去重複**：觸發動作僅掛在該 Beat 第一支有效鏡頭或跨場景首鏡，後續同場景 `SPEAKER_FIX/5` 分割片段改維持自然對戲（`holds natural engagement with the others in the scene`），消除同動作於每段重複演一遍。
  3. **細化逗點／語音切分粒度（`compiler._clean(..., speech=True)`）**：修正僅兩個單字後接孤立逗點的過度碎切（如修正後 Clip 16 完整保留 `"that her father is a man who provides, who stands up,"`）。
- 單元測試：`tests/test_h3_3c2_e2e_polish.py`，且全套回歸測試（含 `test_h3_3*.py`、`test_h3_prompt_v3*.py`、`test_lf2_r4t_f15d_assembly.py`）`74 passed`。

### 2b. `ai-llm q6` 實模型 0 渲染重跑 E2E-1／E2E-2 驗證（`evidence/e2e_stage_b_result.json`）
於隔離 `/tmp/` DB 複本上執行 `run_e2e.py --stage plan --planner-profile q6 --restore-profile iq3s --dry-run`（`0` renders，隨後已恢復 `iq3s` `n_ctx=262144`）：
- **E2E-1**（`elapsed_sec = 37.14`）：`pass = true`、`issues = []`、`scenes_registered = 2`、`expanded_clips = 18`、`max_frames = 141`（`<= 141`）、同場景 `5/5` = `16`、跨場景 `START` = `1`。
- **E2E-2**（`elapsed_sec = 33.27`）：`pass = true`、`issues = []`、`scenes_registered = 2`、`expanded_clips = 30`、`max_frames = 141`（`<= 141`）、同場景 `5/5` = `28`、跨場景 `START` = `1`。
  - 過濾 `4` 段 `NARRATOR:` 旁白（`0` 句入 `<d>`）、抽離 `intentional_vocal_events = ['Alberto laughs', 'Alberto sighs']`、完整保留 `"Silenzio, Bruno!"`、觸發動作僅落於 Clip 1 / 跨場景 Clip 27，Clips 2–26 與 28–30 無動作重複。
- 公開 Discord 外洩：`discord_before = 2061` -> `discord_after = 2061`（`discord_delta = 0`）。

---

## 3. 步驟 3：可逆性演練與交付物

- **Undo 腳本更新與演練**：已更新 `/mnt/c/ai_tools/agent/h3-3c2-phase1-undo.sh` 納入 `h3_3c2_e2e_polish` 與 `h3_3c2_flow_fix`，實跑 `--rehearse` 通過（`REHEARSAL PASSED`，DB `alembic = j9k0l1m2n3o4`、`integrity = ok`、四支 patch 依序反向套用完全符合 `b5c890a`）。
- **審查打包**：`/home/justin/Downloads/h3_3c2_phase1b_review_20261206_004929/`（10 檔，含 `flow_3turn_verify.mp4`、`flow_diagnosis.json`、`flow_render_verify.json`、`e2e1_compiled_summary.{md,json}`、`e2e2_dirty_comparison.{md,json}`、`e2e_stage_b_result.json`、`README.txt`、`SHA256SUMS.txt`；`sha256sum -c` 全數 `OK`，秘密掃描 `0` 命中）。

---

## 暫停待批

請 Justin 實看 `/home/justin/Downloads/h3_3c2_phase1b_review_20261206_004929/flow_3turn_verify.mp4` 的尾音收斂與連講過渡手感，並由總指揮確認後，再核准進入 **H3-3c-2 階段 2** 大量實拍驗證。
