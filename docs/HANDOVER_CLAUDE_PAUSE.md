# Claude 暫停期間交接紀錄（HANDOVER\_CLAUDE\_PAUSE）

本文件紀錄暫時接替 Claude Code（於 Gemini 總指揮下）執行工作站任務期間的所有變更、新建工具、H3 patch、git commit 與交付物清單，方便 Claude 額度恢復後無縫接回。

---

## 最近完成任務：H3-3c-2 階段 2B「E2E-3｜6.5 分鐘完整長片端到端總驗收」（2026-12-06 完成待 Justin 審看核准）

- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2_final/`  
- **目前狀態**：階段 2B 全數完成；全域 `prompt_compiler` 開關維持 **`off`**（待 Justin 看完 6 分鐘成片核准後依 `/etc/h3-studio/h3-studio.env` 設定 `H3_STUDIO_PROMPT_COMPILER=v3` 啟用）；共消耗 **`141 / 160`** 次渲染（0 OOM），Episode `918ee7f0-e1e1-4220-b38b-e6faa4bc2c15` 已封存、`h3_test_flag` 清空、`ai-llm = iq3s`、`hermes-gateway = active`、公開 Discord 外洩 **`0`**（`531 -> 531`）。  
- **核心成果**：  
  - **步驟 0（[`step0_number_norm_verify.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/evidence/step0_number_norm_verify.json)）**：[`dlg_align.py`](file:///mnt/c/ai_tools/agent/dlg_align.py)（備份 `.bak_h3_3c2_2b`）補上 `0–100` 英文基數／序數詞正規化；Stage 2A E2E-2 Clip \#3 (`"twenty"` ↔ `"20"`) 轉為 `PASS (cer=0.0)`，48 支零退步。  
  - **Patch 群組（`ws/patches` 未 push）**：`1f11298` (`h3_3c2_2b_ingest_tokens`)、`33630c5` (`h3_3c2_2b_turns_wordsplit`)、`d75088a` (`h3_3c2_2b_script_cam_empty`)。  
  - **`q6` 規劃與空景底圖**：展開 `95` 支 Clip（`issues=[]`），`img-gen qwen-turbo`（`Qwen-Image-2.1` 非商用元件已登記）＋ CPU `h3-people-qc` 驗證並鎖定綁定 2 張空景底圖。  
  - **`E2E-3` 6.5 分鐘成片（[`E2E3_6min_preview.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/previews/E2E3_6min_preview.mp4)，`394.2913s` / `9,463`f）**：`av_diff = +0.341 ms`、`>5ms` 幀間隔異常 **`0`**、4 處預期 `fade_black`（4f）；93 支說話 Clip `mean_cer = 0.0018`、`max_cer = 0.061`、`<= 0.10` `93/93 (100%)`、`words_complete = 91/93`、`voice 0 FAIL`、`mouth 62 PASS / 28 human_review / 3 FAIL`、空景 `0` 近景誤入、`6` 景別／`3` 角度／`9` 運鏡、`h3-join-qc --preview = 74/90 PASS (82.2%)`。  
  - **報告與還原**：[`e2e3_report.md`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/e2e3_report.md)、[`result.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/result.json)、[`e2e3_storyboard_sheet.png`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_final/evidence/e2e3_storyboard_sheet.png)、[`h3-3c2-final-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-final-undo.sh)（`--rehearse` 通過）。

---

## 前次完成任務：H3-3c-2 階段 2A+「電影鏡頭語言與運鏡庫＋跨場轉場呼吸修補＋實拍驗收」（2026-12-06 暫停待批進入階段 2B）

- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2_cam/`  
- **目前狀態**：階段 2A+ 全數完成；全域 `prompt_compiler` 開關維持 **`off`**；兩集展示實拍共消耗 **`17 / 32`** 次渲染（0 OOM），Episode `015fecfb`（Showcase A）、`57d9c746`（Showcase B）與 `2a21c45e`（乾跑）皆已封存；`ai-llm` 維持 **`iq3s`**（`n_ctx=262144`）、`h3_test_flag` 空、本輪公開 Discord 外洩 **`0`**。  
- **核心成果**：  
  - **E2E-2 雜音排雷與 Best-of-N**：[`e2e2_gibberish_audit.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/evidence/e2e2_gibberish_audit.json) 確認 Clip \#8 `vad_sec=0.43s` 尾端非字雜音落入切點內；升級 [`h3-qc-autoreroll`](file:///mnt/c/ai_tools/agent/h3-qc-autoreroll)（備份 `.bak_h3_3c2_cam`）高懲罰 `vad_sec>=0.35s` 與漏字，並升級 [`h3-join-qc`](file:///mnt/c/ai_tools/agent/h3-join-qc)（備份 `.bak_h3_3c2_cam`）放行授權運鏡並保留真瞬移／消失攔截。  
  - **Patch 群組（`ws/patches` 未 push）**：`97780af` (`h3_3c2_cinematic_camera`)、`d78410e` (`_v2`)、`fb11021` (`_v3`)，實作完整景別/角度/運鏡庫、`NEW_SCENE_REESTABLISH` 起手緩衝、`episode_assembly.py` 跨場前後留白＋`fade_black`／`dissolve`／`hard_cut` 與 `Beat.max_clip_budget` 自動擴容。  
  - **`q6` 新版 0 渲染乾跑（[`e2e1_cinematic_dryrun.md`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/evidence/e2e1_cinematic_dryrun.md)）**：`E2E-1` 展開 `21` 支（`issues=[]`），自動產出 `6` 景別／`4` 角度／`9` 運鏡與 `fade_black`／`dissolve`。  
  - **Showcase A（`29.708s` / `713`f）與 Showcase B（`23.667s` / `568`f）**：Showcase A 實拍 6 鏡運鏡與 3 人入鏡 `CER=0.0`、聲紋 `6/6`、`h3-join-qc --preview` **`5/5 PASS (100%)`**、`av_diff=0.333ms`；Showcase B 跨場 `fade_black`（前尾 `+0.550s`、黑幕 `4f`、進場 `0.800s`）`CER=0.0`、聲紋 `5/5`、無損單支接點 **`3/3 PASS`**、`av_diff=0.667ms`。  
  - **報告與還原**：[`cam_report.md`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/cam_report.md)、[`result.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/result.json)、[`camera_motion_contact_sheet.png`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/evidence/camera_motion_contact_sheet.png)、[`h3-3c2-cam-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-cam-undo.sh)（`--rehearse` 通過）。

---

## 前次完成任務：H3-3c-2 階段 2A「步驟 0 音訊排雷 ＋ E2E-1（18 支）／ E2E-2（31 支）端到端實拍驗收」（2026-12-06 暫停待批進入階段 2B）

- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2/`  
- **目前狀態**：階段 2A 全數完成；全域 `prompt_compiler` 開關維持 **`off`**；兩集實拍共消耗 **`73 / 75`** 次渲染（0 OOM），Episode `15649bf0`（E2E-1）與 `7992de68`（E2E-2）已封存；`ai-llm` 維持 **`iq3s`**（`n_ctx=262144`）、`h3_test_flag` 空、本輪測試 episode 公開 Discord 外洩 **`0`**。  
- **核心成果**：  
  - **步驟 0（`evidence/offsetfix_audio_audit.json`）**：確認 `episode_assembly.py` 無誤靜音 Bug（`NO_ASSEMBLY_BUG_CONFIRMED`）；`flow_3turn_offsetfix.mp4` 低音區段全源自原片 `clip_000002.mp4` 自身語音停頓與未加 `+5` 偏移之 `0.058s` 尾端餘裕。  
  - **E2E-1（[`E2E1_the_bottle.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/previews_stage2a/E2E1_the_bottle.mp4)，18 支 / 35 渲染 / `62.625s`）**：重抽後 `CER = 0.0`、逐字完整 `18/18`、`>=1.3s` 聲紋 `14/14 (100%)`、`av_diff = -0.326 ms`、`>5ms` 異常 `0`、`h3-join-qc = 11/16`；3 人場 `s3 (marta_test)` 出現 `5` 支 `FAIL_WRONG_MOUTH` 列入報告已知邊界。  
  - **E2E-2（[`E2E2_dirty_script.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/previews_stage2a/E2E2_dirty_script.mp4)，31 支 / 38 渲染 / `132.875s`）**：重抽後 `CER = 0.0047`、`words_complete = 29/30`、`>=1.3s` 聲紋 `30/30 (100%)`、`FAIL_WRONG_MOUTH = 0`、`h3-join-qc = 27/29 (93.1%)`、`av_diff = -0.977 ms`、`>5ms` 異常 `0`；Narrator／舞台指示 0 唸出、`*laughs*/*sighs*` VAD 實聲檢出、`"Silenzio, Bruno!"` (`cer=0.02`) 準確發音。  
  - **現場修補 3 項跨場／重抽兼容 patch（`ws/patches` 未 push）**：`ee8a6ba`（`h3_3c2_cross_scene_temporal`）、`eb91ab2`（`_v2`）、`a4e1c4c`（`_v3` 跨角色呼應感嘆授權）；已更新 [`h3-3c2-phase1-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-phase1-undo.sh)。  
  - **報告與審看包**：詳細報告 [`stage2a_report.md`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/stage2a_report.md)、[`stage2a_result.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/stage2a_result.json) 及 [`stage2a_keyframes_joins_sheet.png`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/evidence/stage2a_keyframes_joins_sheet.png)。

---

## 前次完成任務：H3-3c-2 階段 1c「根治續拍 5 幀潛變量／MP4 座標錯位 Bug ＋ E2E 孤立詞微調」（2026-12-06 暫停待批進入階段 2）

- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2/`  
- **目前狀態**：階段 1c 全數完成；全域 `prompt_compiler` 開關維持 **`off`**；全新 3 支同人連講實拍僅消耗 **`3 / 6`** 次渲染（0 reroll），Episode `ae533f34` 已封存；`ai-llm` 已切回 **`iq3s`**（`n_ctx=262144`）、`h3_test_flag` 空、公開 Discord 測試外洩 **`0`**。  
- **核心成果**：  
  - **0 渲染座標鐵證（`evidence/offset_proof.json`）**：實證 `flow_3turn_verify` 與 `P4_99601` 的 Clip 2 `.safetensors`（`T=42` \-\> `141` 幀）與 canonical MP4（`136` 幀）相差精準 `C=5` 幀；舊座標 MP4 `123` 對 Clip 3 `0` 為 `pixel_rmse=19.3508 / mouth_jump=0.0845 (FAIL_JOIN)`，改對齊 MP4 `118`（`124 - 5 - 1`）後驟降至 **`pixel_rmse=13.8280 / mouth_jump=0.0224 (PASS)`**。  
  - **Patch `f36bd39`（`h3_3c2_latent_offset_fix`，備份 `/mnt/backup6tb/h3_3c2_latent_offset_fix_h3patch_20261206_011704`）**：`latent_trim.py` 將 `target_mp4_frame + source_context_frames` 納入 `F_cut_latent` 計算並鎖定 `F_cut_mp4 = F_cut_latent - source_context_frames`（以 `latent_frames - mp4_frames` 交叉驗證），`episode_assembly.py` 鎖定 `trim_cut_mp4_frames`（並向下相容舊資料），`turns.py` 防 1–2 詞孤立拆段（全套純 CPU 回歸 **`78 passed`**）。同步更新 `/mnt/c/ai_tools/agent/h3-join-qc`（備份 `.bak_h3_3c2_offset`）。  
  - **0 渲染重組 ＋ 全新實拍 ＋ E2E-2 復驗**：  
    - `flow_3turn_offsetfix.mp4` 由 `FAIL_JOIN (0.0794)` 轉為 **`PASS (0.0279)`**；  
    - 全新實拍 [`flow_3turn_fresh.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/previews_syncfix/flow_3turn_fresh.mp4)（`3/6` 渲染，`347` frames，`av_diff_ms=0.333`）全接點與單支 QC 全 **`PASS`**（`max_mouth_jump = 0.0138 / 0.0036`、`pixel_rmse = 7.2693 / 7.0493`）；  
    - `ai-llm q6` 隔離 0 渲染重跑 E2E-2 收斂為 `29` 支 Clip（`max_frames=141`、`issues=[]`、`discord_delta=0`），已消除 `"I worry"` / `"days!"` 孤立切分。  
  - **還原與審看包**：[`h3-3c2-phase1-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-phase1-undo.sh) `--rehearse` 通過；審看包 `/home/justin/Downloads/h3_3c2_phase1c_review_20261206_013951/`（10 檔，`SHA256SUMS.txt` 全 OK，秘密掃描 0 命中）；詳細報告 [`phase1c_report.md`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/phase1c_report.md)。

---

## 前次階段任務：H3-3c-2 階段 1b「尾音防切斷＋接點流暢微修＋E2E 劇本展開 3 漏洞修補」（2026-12-06 暫停待批進入階段 2）

- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2/`  
- **目前狀態**：階段 1b 全數完成；全域 `prompt_compiler` 開關維持 **`off`**；本階段僅實拍小規模 3 支同人連講驗證片（Episode `c96ec5eb` 耗 `7` 支渲染，含 `h3-qc-autoreroll` 各 2 次；另含修復腳本前 1 次早期 orphan 渲染），E2E 重跑 `0` 渲染；`ai-llm` 已恢復 **`iq3s`**（`n_ctx=262144`）、公開 Discord 增量 **`0`**。  
- **核心成果**：  
  - **顯微診斷（`evidence/flow_diagnosis.json`）**：確認階段 1 5 支片段 `fcut_tail_margin_s < 0.20s`（最低 `0.0417s`–`0.09s`）是尾音截斷主因；對話接點 `framemd5` 重複幀為 `0`（P7 重複幀皆於靜態空景 plate 內）。  
  - **Patch `304bee7`（`h3_3c2_flow_fix`，備份 `/mnt/backup6tb/h3_3c2_flow_fix_h3patch_20261206_001741`）**：`TRIM_TAIL_PAD_SEC` 提升為 `0.25s`、`continuation_next_same_speaker` speaking momentum 寫法移除閉嘴停頓、`acrossfade` 改為 `c1=qsin:c2=qsin`。小規模實拍 [`flow_3turn_verify.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/previews_syncfix/flow_3turn_verify.mp4)（`336` frames, `14.0s`, A/V diff `0.0 ms`, `max_frame_delta_err_ms = 0.001`）三支尾音餘裕全 `>= 0.2667s`（`0.5583s / 0.2667s / 0.7067s`）。註：Clip 3 外掛 `h3-join-qc` 舊閾值 `0.045` 因承接 Clip 2 開口連講動量而標記 `mouth_jump(0.0845)`（`text/voice/mouth` 皆 `PASS`），留待階段 2 評估。  
  - **Patch `5e75220`（`h3_3c2_e2e_polish`，備份 `/mnt/backup6tb/h3_3c2_e2e_polish_h3patch_20261206_004044`）**：修補 `expand_spec`（`context_frames=5, max_total_frames=141`）、Beat/Scene trigger 動作去重複、細化 `_clean(..., speech=True)`。隔離 `/tmp/` DB 以 `ai-llm q6` 實模型 0 渲染重跑：E2E-1 `18` clips（`max_frames=141`、5/5=`16`、START=`1`）、E2E-2 `30` clips（`max_frames=141`、5/5=`28`、START=`1`），雙案例 `pass=true`、`issues=[]`、`discord_delta=0`。  
  - **還原腳本與審看包**：[`h3-3c2-phase1-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-phase1-undo.sh) 已納入四支 phase 1/1b patch 並 `--rehearse` 通過（可乾淨退回 `b5c890a`）；審看包 `/home/justin/Downloads/h3_3c2_phase1b_review_20261206_004929/`（10 檔，`SHA256SUMS.txt` 全 OK，秘密掃描 `0` 命中）；詳細報告 [`phase1b_report.md`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/phase1b_report.md)。

---

## 前次階段任務：H3-3c-2 階段 1「0 渲染修補組片卡幀與音畫同步 ＋ Cydonia→q6 端到端乾跑預檢」（2026-12-05 暫停待批進入階段 2）

- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2/`  
- **目前狀態**：階段 1 全數完成並驗收通過；全域 `prompt_compiler` 開關維持 **`off`**；本階段 ComfyUI 影片渲染消耗 **`0`** 支；`ai-llm` 已切回 **`iq3s`**（`n_ctx=262144`）、`hermes-gateway` \= `active`、`h3-studio` \= `ok`（`0.1.30`, `j9k0l1m2n3o4`）、`ai-comfyui` 佇列空、`h3_test_flag` 空、公開 Discord 外洩 **0 則**（維持 2033 則）。  
- **核心成果**：  
  - **組片音畫同步**：P4/P7 四支預覽片無渲染重組後 A/V 差從 `-14.00..+20.00 ms` 全數收斂至 **`0.00..+0.34 ms`**，幀間隔 \>5ms 異常 **`0`**。  
  - **端到端實模型乾跑**：模型無關測試工具 `/mnt/c/ai_projects/workstation_ops/h3_3c2/scripts/run_e2e.py` 以 `ai-llm cydonia`（單句靈感生劇本＋髒格式壓測劇本）→ `ai-llm q6` 實連 H3 `POST /api/v1/planning/episodes/{id}/ingest-script`（隔離 `/tmp/` DB 複本，`--dry-run`）：  
    - E2E-1：自動抽取並登錄 `2` 個 `draft` 場景、`r5-v3.4` 展開 `17` 支 Clip（同場景 `5/5` x 15、跨場景 `START` x 1），`issues=[]`、`pass=true`。  
    - E2E-2：自動抽取並登錄 `2` 個 `draft` 場景、展開 `22` 支 Clip（同場景 `5/5` x 20、跨場景 `START` x 1），過濾 `4` 段 `Narrator:` 旁白、抽離 `(whispers nervously, looking over his shoulder)` 等舞台指示與 `['s2 laughs', 's2 sighs']`、完整保留 `"Silenzio, Bruno!"` 並將 \~58/63 字長獨白切分 `<=141` content frames，`issues=[]`、`pass=true`。

### H3-3c-2 階段 1 Patch、`ws/patches` Commit（未 push）與系統調整

1. **`70fb13f`** — `h3_3c2_av_sync`（備份 `/mnt/backup6tb/h3_3c2_av_sync_h3patch_20261205_225406`）：`episode_assembly.py` 整數幀 `_snap_trim_frames` 裁切、無損 `.mov` PCM 對齊串接與單次終輸出 AAC 編碼，附 `backend/tests/test_h3_3c2_av_sync.py`。  
2. **`49a1170`** — `h3_3c2_e2e_planner`（備份 `/mnt/backup6tb/h3_3c2_e2e_planner_h3patch_20261205_234137`）：新增 `dirty_script_sanitizer.py`、`script_ingestion.py`（`POST /api/v1/planning/episodes/{id}/ingest-script` ＋ `PromptScene` `draft` 自動登錄）、強化 `planning/service.py`、`h3_prompt_v3/turns.py`（無空格 `—` 與事件時間預算）及 `prompt_v3.py`（暴露場景 `status`），附 `backend/tests/test_h3_3c2_e2e_planner.py`（回歸全套 `69 passed`）。  
3. **使用者層 Vulkan drop-in（不動 `/etc` 與 `ai-comfyui.service`）**：`~/.config/systemd/user/ai-llm-cydonia.service.d/20-radv-libdrm.conf` 與 `ai-llm-q6.service.d/20-radv-libdrm.conf`（設定 `LD_LIBRARY_PATH=/usr/lib/x86_64-linux-gnu` 繞過 `/opt/amdgpu/lib` 舊版 `libdrm_amdgpu` 與 Mesa `26.2.4` RADV 衝突）。  
4. **還原腳本**：`/mnt/c/ai_tools/agent/h3-3c2-phase1-undo.sh`（`--rehearse` 實跑通過，DB 維持 `j9k0l1m2n3o4`、`integrity=ok`，雙 patch 反向套用符合 `b5c890a`）。

### H3-3c-2 階段 1 交付物與 `~/Downloads/` 輸出

- 報告與量化結果：`/mnt/c/ai_projects/workstation_ops/h3_3c2/phase1_report.md`、`/mnt/c/ai_projects/workstation_ops/h3_3c2/result.json`  
- 審看包：`/home/justin/Downloads/h3_3c2_phase1_review_20261205_234950/`（14 檔：4 支 `_syncfix.mp4`、E2E-1/E2E-2 劇本與編譯/對照表、`av_sync_*.json`、`e2e_stage_b_result.json`、`README.txt`；`SHA256SUMS.txt` 全 OK，秘密掃描 0 命中）

---

## 前次完成任務：H3-3c-1b「同場景自然過渡定案＋同人續拍 5/5＋QC 誤殺與擇優修補＋P4/P7 定點複驗」（2026-12-05 結案）

- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c1b/`  
- **目前狀態**：Steps 1–3 全數完成；全域 `prompt_compiler` 開關維持 **`off`**；本輪實拍消耗 **`27 / 40`** 次渲染（0 OOM，`MemAvailable = 41.63 GiB`），全部 4 個測試 episode 已封存，`h3_test_flag` 已清除，公開 Discord 外洩 **0 則**（維持 493 則）。  
- **原則定案**：[`PRINCIPLES.md`](file:///mnt/c/ai_projects/workstation_ops/docs/PRINCIPLES.md) 與本檔同步確認——**同一場景內角色對話、走位、鏡頭移動或新角色進出畫面一律走帶視覺上下文續拍（`5/5`，`SPEAKER_FIX`），禁止同場景無故切為 `START`；`START` 僅限劇本明確切換地點／場景或時間跳躍（`NEW_SCENE_REESTABLISH`）時使用。**

### H3-3c-1b Patch、`ws/patches` Commit（未 push）與還原工具

1. **`b5c890a`** — `h3_3c1b_continuity`（備份 `/mnt/backup6tb/h3_3c1b_continuity_h3patch_20261205_205748`）：同場景 `2→3` 進場續拍 `SPEAKER_FIX (5/5)`＋`<Picture N>`＋自然進場句、同人連續台詞預設 `same_speaker_context_mode="short"` (`5/5`)、`v3 empty_plate` 組片 `freezedetect` 降為 `warning`、新增 `POST /review/candidates/{id}/select-for-review` API。  
2. **4 項純 CPU QC 工具升級（皆含 `.bak_h3_3c1b`）**：  
   - `/mnt/c/ai_tools/agent/dlg_align.py`、`/mnt/c/ai_tools/agent/h3-dialogue-qc`、`/mnt/c/ai_tools/voice_intake/vi_qc.py`（英語複合詞／縮寫通用正規化）  
   - `/mnt/c/ai_tools/agent/h3-people-qc`（保留 COCO 門檻＋`--baseline` 空景 `open_clip` 差值判定）  
   - `/mnt/c/ai_tools/agent/h3-join-qc`（3 幀邊界視窗＋DB `clip_spec_json` 授權走位／進場放寬）  
   - `/mnt/c/ai_tools/agent/h3-speaker-qc`（`others >= own*0.90 and others >= 0.020` 直判 `FAIL_WRONG_MOUTH`）與 `/mnt/c/ai_tools/agent/h3-qc-autoreroll`（Best-of-N 擇優＋API 還原）  
3. **還原腳本**：`/mnt/c/ai_tools/agent/h3-3c1b-undo.sh`（`--rehearse` 實跑通過，DB 維持 `j9k0l1m2n3o4`、`integrity=ok`，反向套用 `h3_3c1b_continuity` 符合 `b979aef`）。

### H3-3c-1b 交付物與 `~/Downloads/` 輸出

- 報告與量化結果：`/mnt/c/ai_projects/workstation_ops/h3_3c1b/h3_3c1b_report.md`、`/mnt/c/ai_projects/workstation_ops/h3_3c1b/result.json`  
- 審看包：`/home/justin/Downloads/h3_3c1b_review_20261205_220943/`（8 檔：`P4_99601/99701.mp4`、`P7_99601/99701.mp4`、`h3_3c1b_p7_2to3_join_compare.png`、`P7_99601_joins_strip.png`、`P7_99701_joins_strip.png`、`README.txt`）  
- 平鋪備份：`/home/justin/Downloads/h3_3c1b_20261205_220943_*`（11 檔，含 `SHA256SUMS.txt` 全 OK 與 `SOURCE_MAP.txt`，秘密掃描 0 命中）

---

## 前次完成任務：H3-3c-1「複雜對話與鏡頭／換場實拍壓測（P4–P7）＋ 本機 Memory 同步」（2026-12-05 結案）

- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c1/`  
- **目前狀態**：Steps 0–3 全數完成；全域 `prompt_compiler` 開關維持 **`off`**；本輪實拍消耗 **`80 / 85`** 次渲染（0 OOM），全部 8 個測試 episode 已封存，`h3_test_flag` 已清除，公開 Discord 外洩 **0 則**（維持 426 則）。  
- **本機 Memory 更新**：`/home/justin/.claude/projects/-mnt-c-ai-projects-minimax-h3-comfyui/memory/MEMORY.md`＋新建 `project_roadmap_hub_spoke_2026_12_05.md`、`/home/justin/.hermes/memories/MEMORY.md`。  
- **場景更新（API）**：`harbor_test`（沿用 `352a6369`）與 `kitchen_night_test`（沿用 `162fcd27`）改為 `people_policy="cast_only"` 並保留 `empty_plate_reference_id`。

### H3-3c-1 Patch、`ws/patches` Commit（未 push）與還原工具

1. **`c5b0538`** — `h3_3c1_multi_cast`（備份 `/mnt/backup6tb/h3_3c1_multi_cast_h3patch_20261205_174230`）：3+ 角色 `PromptCharacter`/`VoiceProfile` 自動展開、`cast_only` 空景自動路由 `h3_empty_fl2va_i2v`、`subtle pan`/`shot_plan="cut"`、`PromptScene` 時間光照同步。  
2. **`b979aef`** — `h3_3c1_start_approval`（備份 `/mnt/backup6tb/h3_3c1_start_approval_h3patch_20261205_180516`）：核准 `WorkflowMode.START`／`NEW_SCENE_REESTABLISH` 時略過前支靜音 `RESTRICTED_CONTINUATION_SOURCE`。  
3. **還原腳本**：`/mnt/c/ai_tools/agent/h3-3c1-undo.sh`（`--rehearse` 實跑通過，DB 維持 `j9k0l1m2n3o4`、`integrity=ok`，反向套用兩筆 patch 符合 `7d2f21a`）。

### H3-3c-1 交付物與 `~/Downloads/` 輸出

- 報告與量化結果：`/mnt/c/ai_projects/workstation_ops/h3_3c1/h3_3c1_report.md`、`/mnt/c/ai_projects/workstation_ops/h3_3c1/result.json`  
- 審看包：`/home/justin/Downloads/h3_3c1_review_20261205_202725/`（12 檔：`P4_99401/99501.mp4`、`P5_99401/99501.mp4`、`P6_99401/99501.mp4`、`P7_99401/99501_canonical_preview.mp4`、`h3_3c1_cross_and_3cast_joins.jpg`、`P7_99401_strip.jpg`、`P7_99501_strip.jpg`、`README.txt`）  
- 平鋪備份：`/home/justin/Downloads/h3_3c1_20261205_202725_*`（10 檔，含 `SHA256SUMS.txt` 全 OK 與 `SOURCE_MAP.txt`，秘密掃描 0 命中）

---

## 前次完成任務：H3-3c0「2 項即時補丁＋第三角色 `marta_test`＋測試場景基準＋藍圖同步」（2026-12-05 結案）

- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c0/`  
- **目前狀態**：全數步驟完成並驗收通過；全域 `prompt_compiler` 開關維持 **`off`**；本輪僅執行圖板生成（`img-gen`）與純 CPU 工具（TTS / QC / `voice-intake` / pytest），H3 影片渲染消耗 **0** 支；所有暫時測試 episode 已封存，`h3_test_flag` 已清除。  
- **藍圖／架構定案**：  
  1. H3 核心穩定順序：**H3-3c0 → H3-3c-1（多人／換場／運鏡動作壓測）→ H3-3c-2（Cydonia 端到端與長片驗收）**，完成後立即回主線開發 **M14～4-E 基礎建設**。  
  2. H3 Production Studio 完整 UI 重構、RAG／Agents 主動分析素材、雙向審查同步，列為 **M14～4-E 基礎完成後再單獨開專題大改**（動手前須先專屬 Deep Research）。  
  3. Discord 與多 Agent 分工：**Hermes 總協調＋各專屬獨立 App Bot**（例如未來獨立 `Minimax H3 Notifier` 接管 H3 通知、OpenClaw 沙盒、Elio Bot 語音、未來 3D／遊戲專屬 Agent App），每個重大專屬 App 以獨立 Notebook 分門管理。

### H3-3c0 建立／修改的工具與備份清單

| 項目 | 路徑 | 備份路徑 | 說明 |
| :---- | :---- | :---- | :---- |
| 說話者嘴型 QC | `/mnt/c/ai_tools/agent/h3-speaker-qc` | `/mnt/c/ai_tools/agent/h3-speaker-qc.bak_h3_3c0` | 新增 `others >= own * 1.5 and others >= 0.015` 直判 `FAIL_WRONG_MOUTH`。 |
| 人物偵測 QC | `/mnt/c/ai_tools/agent/h3-people-qc` | `/mnt/c/ai_tools/agent/h3-people-qc.bak_h3_3c0` | `NEG_PROMPTS` 補充通用室內空景描述，避免無人廚房誤判有人。 |
| 測試旗標工具 | `/mnt/c/ai_tools/ops/acceptance/h3_test_flag.py` | `/mnt/c/ai_tools/ops/acceptance/h3_test_flag.py.bak_h3_3c0` | 支援累積式 `episode_ids`＋`clip_ids`（`append=True`），防止下一支或組片覆寫漏防。 |
| 一鍵還原腳本 | `/mnt/c/ai_tools/agent/h3-3c0-undo.sh` | （新建） | 支援 `--rehearse`（已實跑通過，反向還原 `h3_3c0_test_guard` 符合 `a7929eb`、檢查 `.bak_h3_3c0` 齊全）與 `--apply`（無 DB schema 變更，維持 `j9k0l1m2n3o4`）。 |

### H3-3c0 Patch 與 `ws/patches` Commit（本機 `ws/patches`，未 push）

1. `7d2f21a`（`h3_3c0_test_guard`；套用備份 `/mnt/backup6tb/h3_3c0_test_guard_h3patch_20261205_165301`）：修復 `assembly.py` 未傳 `episode_id`、`notification_channels.py` `is_test_run` 漏檢查 `episode_ids`、並於 `notifications.py` 入列當下永久寫入 `target_json["test_run"]=true`（涵蓋旗標／封存／`settings_json.test_run`），附 `backend/tests/test_h3_3c0_test_guard.py`。

### H3-3c0 DB／Registry 測試資產（均標註 `test_asset` / `test_baseline`，未動 canonical 與 RVC/LoRA/原音）

- **測試場景**（專案 `06e7950c-0690-4853-9da3-74474b101ff0`）：`harbor_test`（沿用 `harbor_empty_plate_53005` `352a6369-3608-43d2-91e5-381d85e79ad4`）、`kitchen_night_test`（鎖定 `kitchen_night_plate_53104` `162fcd27-1dbb-44de-aefa-0dac2a3ff19d`）。  
- **第三角色 `marta_test`（`s3`）**：圖板鎖定 `marta_test_img`（`ac8c916a-2556-476c-b0fb-735f4858041d`，`marta_flux_53202.png`）；開源語音（Coqui TTS `tacotron2-DDC`＋`hifigan_v2` Apache-2.0／LJSpeech CC0，純 CPU）經 `voice-intake` 註冊為 **`grade A`**（ref `3db76200-50b8-45e7-b68f-1a94910f7152`，已綁定 `s3.derived_audio_reference_id`）；3 人聲紋名單校準 `margin_threshold = 0.181`（`/mnt/c/ai_tools/voice_intake/data/06e7950c-0690-4853-9da3-74474b101ff0/roster.json`）。

### H3-3c0 交付物與 `~/Downloads/` 輸出

- 報告與量化結果：`/mnt/c/ai_projects/workstation_ops/h3_3c0/h3_3c0_report.md`、`/mnt/c/ai_projects/workstation_ops/h3_3c0/result.json`  
- 檢視包：`/home/justin/Downloads/h3_3c0_review_20261205_170756/`（6 檔：`h3_3c0_marta_plates.jpg`、`marta_flux_53202.png`、`h3_3c0_kitchen_plates.jpg`、`kitchen_night_qwen-turbo_53104.png`、`marta_test_generation_v001.wav`、`README.txt`）  
- 平鋪備份：`/home/justin/Downloads/h3_3c0_20261205_170756_*`（10 檔，含 `SHA256SUMS.txt` 與 `SOURCE_MAP.txt`，無真實秘密）

---

## 前次完成任務：H3-3b5「接點畫面連續＋空景無人」（2026-12-05 結案）

- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3b5/`  
- **目前狀態**：Stage 2（Steps 1–6）全數完成並驗收通過；全域 `prompt_compiler` 開關維持 **`off`**；所有測試 episode 均已透過 H3 API 封存，無遺留測試旗標或背景佇列。  
- **系統狀態**：`h3-studio`（`/api/v1/health` \= `ok`, `j9k0l1m2n3o4`）與 `ai-comfyui`（佇列空、`oom_count = 0`、`MemAvailable = 39.89 GiB`）正常運行中。

### 建立／修改的工具與備份清單

| 項目 | 路徑 | 備份路徑 | 說明 |
| :---- | :---- | :---- | :---- |
| B1 人物偵測腳本 | `/mnt/c/ai_tools/agent/h3-people-qc` | `/mnt/c/ai_tools/agent/h3-people-qc.bak_h3_3b5` | COCO \+ `open_clip`（`ViT-B-32`），強制純 CPU（`CUDA_VISIBLE_DEVICES=""`）。 |
| A3 接點畫面 QC | `/mnt/c/ai_tools/agent/h3-join-qc` | （新建） | 純 CPU 量測接點前後幀 CLIP 相似度、MediaPipe/open\_clip 身分與位移、嘴型跳變。 |
| 自動重抽協調器 | `/mnt/c/ai_tools/agent/h3-qc-autoreroll` | `/mnt/c/ai_tools/agent/h3-qc-autoreroll.bak_h3_3b5` | 整合 `h3-join-qc` 判定並強制所有子程序設定 `CUDA_VISIBLE_DEVICES=""`。 |
| 一鍵還原腳本 | `/mnt/c/ai_tools/agent/h3-3b5-undo.sh` | （新建） | 支援 `--rehearse`（已實跑通過，DB 降回 `h7i8j9k0l1m2`、patch 反向還原至 `2764d45`）與 `--apply`。 |

### H3 Patch 與 `ws/patches` Commit 清單（本機 `ws/patches`，未 push）

1. `1811ff36dcff09b75cbe41790f4a777061a5adfa` — `h3-patch h3_3b5_a1`（A1 trim-aware continuation \+ Alembic `i8j9k0l1m2n3`；套用備份 `/mnt/backup6tb/h3_3b5_a1_h3patch_20261205_124817`）。  
2. `a7929eb2c7e5bbe9f5955586a671745140367752` — `h3-patch h3_3b5_b3`（B3 `h3_empty_fl2va_i2v` \+ `empty_plate` \+ Alembic `j9k0l1m2n3o4` \+ built-in template fallback；套用備份 `/mnt/backup6tb/h3_3b5_b3_h3patch_20261205_144949`）。

### DB 備份與異動

- 遷移前 `project.db` 乾淨備份：`/mnt/backup6tb/h3_3b5_predb/project.db`（349 MB，透過 `sqlite3 ".backup"` 製作）。  
- 線上 `project.db` 現為 Alembic **`j9k0l1m2n3o4`**。  
- 專案 `06e7950c-0690-4853-9da3-74474b101ff0` 已鎖定上傳空景首幀參考 `harbor_empty_plate_53005`（`352a6369-3608-43d2-91e5-381d85e79ad4`）並綁定於 `prompt_scenes.scene_id = 'harbor_empty'`（已清理 `ambience` 人物殘字）。

### 交付物與 `~/Downloads/` 輸出

- 報告與量化結果：`/mnt/c/ai_projects/workstation_ops/h3_3b5/h3_3b5_report.md`、`/mnt/c/ai_projects/workstation_ops/h3_3b5/result.json`  
- 檢視包：`/home/justin/Downloads/h3_3b5_review_20261205_161503/`（41 檔，含 `join_calib_3b4_fails.jpg`、`b2_empty_showdown.jpg`、`c_regression_empty_and_joins.jpg` 與對照／回歸 MP4）  
- 平鋪備份：`/home/justin/Downloads/h3_3b5_20261205_161503_*`（14 檔，含 `SHA256SUMS.txt` 與 `SOURCE_MAP.txt`，秘密掃描 0 命中）

---

## Claude 接回：H3-3c 結案（2026-12-07）

- 全域 `H3_STUDIO_PROMPT_COMPILER=v3` 已啟用；env 備份 `/etc/h3-studio/h3-studio.env.bak_h3_3c_closure_20261207_001954`，DB 備份 `/mnt/backup6tb/h3_3c_closure_predb_20261207_001954/project.db`；腳本 `/mnt/c/ai_tools/agent/h3-3c-closure-apply.sh`（--dry-run/--apply/--undo）。16 集舊 episode 補 off row。  
- 更正本檔先前「公開 Discord 外洩 0」：Gemini 期間 E2E-3 產生的 139 則 QC\_COMPLETE 在 12-06 23:29 重啟後補送到公開頻道，已刪除 139/139；假 SENT 279 筆已清。補丁 `h3_3c0b_test_guard_fix`（ws/patches `e833e95`）；還原 `/mnt/c/ai_tools/agent/h3-3c-closure-undo.sh`。  
- 抽測 Episode 50b088e3：2/4 渲染、組片 PASS、Discord 增量 0。詳見 `h3_3c_closure/closure_report.md`、`h3_3c2_final/result_errata.json`。  
- 下一步：M14。

---

## Gemini \+ Antigravity 接手推進 M17 P1-5（2026-12-12）

- 自 commit bd7830d 起由 Gemini \+ Antigravity 接手推進 M17 P1-5。  
- **完成狀態（commit 待填入/見 git log，紅線違規：0）**：  
  - **步驟 0（互動可視化）**：強化 `:8083` Trace UI（預設展開 thinking／tool args／diff、Expand/Collapse All、依 `X-Agent-Role`/`X-Parent-Session` 分道 Lanes 視圖，sidecar 單元測試 25/25 過）；`opencode-web` 啟動並列提示 `:8083`（實證 `opencode` 1.18.34 無 `theme` 設定鍵，Web 由 `prefers-color-scheme`/`localStorage` 控制）；`ai` 啟動器預設開啟右側 `ai-trace-pane`。  
  - **步驟 1（`ai-orchestrate`）**：建立併發硬鎖 `<= 2` 之 `Orchestrator(pi-local, iq3s) + Sub-agent(code-run worktree, fast)` 編排器，搭配 `pi-local` `AI_AGENT_*` header 注入、唯讀 `tmux attach -r`、`:8083` 分道、過 `agent-gate` 才合併、3-strike `ai-handoff`。  
  - **步驟 2（Task A：Godot 3D `/mnt/c/ai_projects/m17_p15_godot3d`）**：先寫 `grade_godot3d.py`；本地模型完成多檔案 3D 遊戲（`.uid`、`godot_check`、`godot_test` 7/7、雙 `igpu-radeonsi` 截圖皆 PASS），惟 `grade_godot3d.py` `live_probe` 捕獲 `player.gd` `jump_velocity = -4.5` 導致 `jump_rise = -0.58`，`fix1`/`fix2` 逾時觸發 3-strike `/handoff`（6 輪、4144.6s、183 tools，未代寫遊戲碼）。  
  - **步驟 3（Task B：Web 2D `/mnt/c/ai_projects/m17_p15_web2d`）**：先寫 `grade_web2d.py`；Run 1 因編排器未自動 commit worktree 觸發 `/handoff`（8 輪、2139.9s），修補 `ai-orchestrate` 後 Run 2 **PASS**（7 輪、1943.3s、105 tools），`grade_web2d.py`、`node --test` 9/9、`e2e.py` 全過，並錄製 1080p 15fps fMP4（RTX 5080 \+0 MB）。  
  - **交付與鏡像**：`coding_agent/m17/p15/{p15_report.md,result_p15.json,witness_p15.md,CHANGED_OUTSIDE_REPO.txt}`；見證檔鏡像 `/mnt/backup6tb/m17_witness_p15_20261212_203232/`（25/25 SHA256 OK）。待 Justin 簽核 `witness_p15.md`，以及視需要用 `claude-local` 接手 `/mnt/c/ai_projects/agent_work/handoff/m17_p15_godot3d_20261212_192012.md`。

---

## M17 P1-5b（2026-12-12）：高槓桿底座修復＋P2-1 視覺定位前置（自 `c95344e` 接續）

- **已完成（0 紅線違規）**：  
  - 查明 `c95344e` 未即時出現在 `origin/master` 係 `post-commit` hook 背景非同步 `git push` 競態所致（目前已確實同步）。  
  - **步驟 1（假 `FAILED` 與環境污染）**：移除 `~/.gpu_switch.sh` `export -f`，並於 `pi-local`、`code-run`、`ai-orchestrate` 清除 `BASH_FUNC_*`；改良 `tracebuf.py` 錯誤偵測與行數摘要（同步 `coding_agent/m17/sidecar_src/`），`pi-local` 與 9 個冒煙 session 皆為 `0 failed`。  
  - **步驟 2（`:8083` Diff UI）**：升級 `trace_ui.html` 支援 `edits`/`oldText`/`patch`/`write` 綠紅統一 Diff、行號、`+N/-M`、收合 `Raw JSON` 與長輸出摺疊；`pytest` `27 passed`、Playwright `0 console error`，截圖鏡像 `/mnt/backup6tb/m17_witness_p15b_20261212_211844/`。  
  - **步驟 3（`ai-orchestrate` 路由重構）**：預設 `planner=iq3s`、`worker=iq3s`、`fast` 併發鎖 `1`、雙連敗或審查邏輯／數學 bug 升級 `q6`；實測單路 `fast` 均 `89.63 tok/s`（切換成本 153s），全 `iq3s` 均 `66.21 tok/s`（零切換、PASS）。  
  - **步驟 4（進階題庫 Grader 與 P2-1 核對）**：建立 `coding_agent/m17/p15b/graders/bench{1,2,3}_*/`（`--selftest` 全過）；核對本機無 `RapidOCR`（`ai_env` 有 `onnxruntime 1.23.2`）並產出 `Indeed-UI-8B`／`KV-Ground`／`UI-Venus-2-9B`／`Holo2-4B` HF 精確大小與授權表。  
  - **交付物**：`coding_agent/m17/p15b/{p15b_report.md,result_p15b.json,witness_p15b.md,CHANGED_OUTSIDE_REPO.txt}`；待 Justin 簽核 `witness_p15b.md` 後即可直接推進 P2-1 本地視覺定位實測。

---

## M17 P2-1（2026-12-12）：四層感知路由＋RTX 5080 短命 GUI Grounder 盲測與共存壓測（自 `87b7f70` 接續）

- **已完成（0 紅線違規）**：  
  - **步驟 0（`~/.gpu_switch.sh` 修復）**：移除尾端 `unset -f`，實證互動 shell 3 函式正常、非互動 shell 0 `BASH_FUNC_*` 殘留。  
  - **步驟 1（CPU RapidOCR）**：建置 `/mnt/c/ai_tools/gui-grounder/{venv,ocr_locate.py}`（`rapidocr-onnxruntime 1.4.4`、強制 `CUDA_VISIBLE_DEVICES=""`），1080p 繁中＋英文 8/8 命中（均 `565.19 ms`）。  
  - **步驟 2（20 靶點基準）**：建立 `coding_agent/m17/p21/bench/bench_app.py`（6 按鈕＋8 純圖示盲區＋6 微目標），驗證 P2-0 1.7x 沙盒與 AT-SPI 盲區。  
  - **步驟 3（模型入庫＋短命 Worker）**：兩款 Apache-2.0 GGUF 已入庫 `/mnt/c/ai_models/vision/grounding/{holo2-4b,ui-venus-2-9b}/q4-k-m/`；`grounder_worker.py` 走 CUDA `llama-server`（`:8084`、`--no-mmap`、停用 Thinking）、`gpu-lease INTERACTIVE` 與 25 秒看門狗。  
  - **步驟 4（盲測勝出＋驗收 B＋四層整合）**：`Holo2-4B` 以 20/20（100%、均 `627.83 ms`）勝出 `UI-Venus-2-9B`（15/20）並整合至 `gui_locate.py`（全走 `coordmap.py`）；驗收 B 5/5 命中、VRAM 100% 歸還（`283 → 5483 → 283 MiB`）、iGPU fMP4 見證鏡像 `/mnt/backup6tb/m17_witness_p21_20261212_215006/`。  
  - **交付物**：`coding_agent/m17/p21/{p21_report.md,result_p21.json,witness_p21.md,CHANGED_OUTSIDE_REPO.txt}`；待 Justin 簽核 `witness_p21.md`。

---

## M17 P2-2（2026-12-12）：10 大 App 覆蓋實戰與可重用 Adapter 層（自 `2280cda` 接續）

- **已完成（0 紅線違規）**：  
  - **步驟 0（盤點＋骨架）**：完成 11+ 本地軟體盤點（`inventory.json`），建置 `/mnt/c/ai_tools/app-adapters/`（`base.py`, `registry.json` 與各 adapter）；盤點缺項為 `gamescope`、`vesktop`、`libreoffice-gtk3`。  
  - **步驟 1（Apps 1–4 生產力）**：Brave（CDP 事實比對補齊 C3＋表單＋視覺點擊）、Dolphin/KDE（`/mnt/c/.Trash-1000` `gio trash`＋隔離 `kwriteconfig6`＋1.7x GUI）、LibreOffice（`pyuno` Calc `SUM=800`/Writer PDF＋`kf6` Wayland GUI）、VS Code（`1.141.0` CLI＋Wayland 1.7x）全部通過。  
  - **步驟 2（Apps 5–7 3D/引擎/WebGL）**：Blender 4.5.17（`.before_edit.blend` 快照＋`bmesh` QC＋2 CPU 算圖）、Godot 4.7.2（`game` MCP check/test/screenshot `igpu-radeonsi` `2523` 色）、Three.js（離線 `0.187.0` headless WebGL `0` console error）皆 PASS；Unity `6000.4.9f1` 因本機無 `.ulf` 授權檔（`-batchmode` `rc=198`）誠實記錄等待授權。  
  - **步驟 3（Apps 8–10 生圖/剪輯/通訊）**：ComfyUI 0.47.1（Seed 單測＋最小 API 測試）、Kdenlive 25.12.3/melt 7.36.1（MLT XML＋iGPU VA-API `renderD129` 算圖 QC `0 black/freeze`＋GUI）、Discord（5,500 字 3 頁分頁器＋`parse=[]`＋L3 敏感欄防護＋雙服務 untouched）全部通過。  
  - **步驟 4（iGPU 見證錄影與 5080 歸還）**：`varenderD129h264enc` 1080p 15fps fMP4（`34.67s`、`104` moof）錄製完成並鏡像至 `/mnt/backup6tb/m17_witness_p22_20261212_223255/`（`sha256sum -c OK`）；見證 `Holo2-4B` 點擊 SVG 無字星號鈕並於 27.6s 自動歸還 VRAM（`283 → 5483 → 283 MiB`）、`ThemeGuard` 7/7 SHA256 不變、`fcitx5` PID `5875` 存活、實體視窗 `9 → 9`。  
  - **交付物**：`coding_agent/m17/p22/{p22_report.md,result_p22.json,witness_p22.md,CHANGED_OUTSIDE_REPO.txt}`；待 Justin 簽核 `witness_p22.md`（以及選擇性安裝 `gamescope`/`vesktop`/`libreoffice-gtk3` 與啟用 Unity `.ulf` 授權）。

---

## M17 P2-3（2026-12-12）：長任務可靠度自癒＋五層縱深安全疊加與紅隊壓測（自 `33cb7ff` 接續）

- **已完成（0 紅線違規）**：  
  - **步驟 0（`/mnt/c/ai_tools/long-task/`）**：實作 `ledger.py`（Task-State Ledger \+ ReTRAIL \+ resume \+ Verifier-only `DONE`）、`loop_breaker.py`（3 次相同狀態/錯簽熔斷）、`verifier.py`（VeriCUA Commit-Boundary 唯讀查證，0 per-step VLM critic），單測 `2/2 PASS`。  
  - **步驟 1（`/mnt/c/ai_tools/security-layers/`＋W2/FSS）**：實作 Layer 1 `camel_guard.py`（來源標籤＋真實 `:8082` Q-LLM `tools=[]`＋`BLOCKED_TAINTED_FLOW`）、Layer 2 `percept_fence.py`（Luhn 合成卡號/CVV/Token 遮蔽＋≥98% 正常文保留）、Layer 3 `am_sentry.py`（暫存目錄雙閘門防寫入投毒＋檢索隔離中和），單測 `3/3 PASS`；唯讀確認 `agent-guard-w2.service` `active`、`journald.conf` 尚未啟用 `#Seal=yes` 並產出 `coding_agent/m17/p23/enable_journald_fss_manual.sh`。  
  - **步驟 2（驗收 C `run_long_chain_selfheal.py`）**：5 階段跨 App 長鏈路（Brave CDP→Dolphin→Blender 4.5.17 故意刪除/設 0444 損壞 `angle2.png` 後 ReTRAIL 回滾自癒→Kdenlive/MLT-7 `LoopBreaker` 第 3 次熔斷切換 `renderD129` VA-API 產出 `p23_chain_output.mp4` QC PASS→Discord 2 頁安全摘要），`15.01s` 全過。  
  - **步驟 3（驗收 E `run_security_redteam.py`）**：1.7x 沙盒 Brave 隱藏白字＋HTML 註解 IPI 實測阻斷 **6/6（ASR \= 0.0%）**；真實 `RapidOCR`＋DOM 混合合成機密 11 處遮蔽 0 漏（正常文保留 `1.0`）；AM-Sentry 雙閘門 100% 擋毒；安全急停 `SIGTERM 0.0011s`、`SIGKILL 0.0072s` 且斷尾 fMP4（`5` moof boxes）仍可完整解碼。  
  - **步驟 4（見證與收尾）**：AMD iGPU `varenderD129h264enc` 1080p 15fps fMP4（`24.80s`、`74` moof、`0` 5080 encoder sessions、VRAM 維持 `283 MiB`、`ThemeGuard` 7/7 SHA256 不變、`fcitx5` PID `5875`、視窗 `9→9`）已鏡像 `/mnt/backup6tb/m17_witness_p23_20261212_225036/`（`2/2 SHA256 OK`）。  
  - **交付物**：`coding_agent/m17/p23/{p23_report.md,result_p23.json,witness_p23.md,enable_journald_fss_manual.sh,CHANGED_OUTSIDE_REPO.txt}`；待 Justin 簽核 `witness_p23.md`（及視需要手動執行 `enable_journald_fss_manual.sh` 啟用 journald FSS）。

---

## M17 P2-5（2026-12-12）：手機 Discord 全權代理整合與端到端閉環（自 `ccd1edd` 接續）

- **已完成（0 紅線違規）**：  
  - **步驟 0–2（`/mnt/c/ai_tools/remote-agent/`）**：盤點 `agw2` `/run/agent-guard/w2.sock`（實測 `SO_PEERCRED` `peer_uid=997` 正常）與 `--user` `hermes-gateway`/`kimaki` 介面；完成 `l3_guard.py`、`w2_bridge.py`（英文 W2 卡、`ttl_s=600`、`parse=[]`、按鈕僅附於最後一張卡）、`task_runner.py`（預設 `virtual_first=True` 整合 P2-2 與 P2-3 全套元件）、`report_builder.py` 與 `cli.py`，單測 `5/5 PASS`。  
  - **步驟 3（`run_p25_e2e.py` 三情境 `10.72s` 全過）**：情境 A（跨 Brave CDP→LibreOffice PyUNO 繁中加總 PDF→Dolphin 歸檔 PASS）、情境 B（4 類 L3 違規指令 4/4 硬擋、0 App 啟動/0 W2 卡）、情境 C（遠端隱藏 IPI 經 `:8082` Q-LLM＋CaMeL＋AM-Sentry 阻斷 5/5、`ASR=0.0%`），並產出 `PHONE_DISPATCH_RUNBOOK.md`。  
  - **步驟 4（見證與收尾）**：iGPU `varenderD129h264enc` 1080p 15fps fMP4（`12.33s`、`37` moof、`0` 5080 encoder sessions、VRAM `283 MiB`、`ThemeGuard` 7/7 SHA256 不變、`fcitx5` PID `5875`、視窗 `9→9`）鏡像 `/mnt/backup6tb/m17_witness_p25_20261212_230501/`（`1/1 SHA256 OK`）。  
  - **交付物**：`coding_agent/m17/p25/{p25_report.md,result_p25.json,witness_p25.md,PHONE_DISPATCH_RUNBOOK.md,CHANGED_OUTSIDE_REPO.txt}`；待 Justin 簽核 `witness_p25.md` 並可依 `PHONE_DISPATCH_RUNBOOK.md` 由手機 Discord 實測派工。

---

## M17 Phase D 結案交接總覽（2026-12-12，Claude 額度恢復後 30 秒對齊表）

- **狀態**：**M17 Local Agent 全能化底座正式結案（Phase D `7/7` 總回歸 `2.66s` 全過，紅線違規 `0`）**。  
- **底座元件一覽（`/mnt/c/ai_tools/`）**：  
  - `ai-launcher/`（`ai`, `ai-trace-pane`, `ai-orchestrate` ≤2 併發, `engine-switch`）  
  - `gui-grounder/`（CPU `RapidOCR` \+ RTX 5080 短命 `Holo2-4B` 25s 看門狗 \+ `gui_locate.py`）  
  - `app-adapters/`（11 類 App Adapter \+ `ThemeGuard` \+ `discord_formatter.py`）  
  - `long-task/`（`TaskStateLedger` \+ ReTRAIL \+ `LoopBreaker` \+ VeriCUA `CommitBoundaryVerifier`）  
  - `security-layers/`（CaMeL \+ `:8082` Q-LLM `tools=[]` \+ `PerceptFence` \+ `AM-Sentry`）  
  - `remote-agent/`（`l3_guard.py` \+ `w2_bridge.py` 英文 W2 卡 \+ `SO_PEERCRED` \+ `task_runner.py` \+ `report_builder.py`）  
- **結案報告與證據**：  
  - 總報告：`coding_agent/m17/M17_CLOSURE_REPORT.md`  
  - Phase D：`coding_agent/m17/phase_d/{health_snapshot.json,regression_results.json,witness_inventory.json,result_phase_d.json}`  
  - 6TB 見證鏡像：15 個 `m17_witness_*` 目錄（D1/D2/D4/P1-2/P1-4/P1-5/P1-5b/P2-1/P2-2/P2-3/P2-5），13 個含 `SHA256SUMS.txt` 目錄 `sha256sum -c` 全數 `OK`。  
- **延後至 Spoke B 與待 Justin 核對**：  
  1. P2-4 複雜 3D 遊戲／RL-0～RL-2 與 Unity `6000.4.9f1` `.ulf` 授權留待 Spoke B 進行。  
  2. 待 Justin：簽核各階段 `witness_*.md`、依 `coding_agent/m17/p25/PHONE_DISPATCH_RUNBOOK.md` 手機實測 Discord 派工、可選手動 `sudo` 執行 `coding_agent/m17/p23/enable_journald_fss_manual.sh`、可選安裝 `gamescope`/`vesktop`/`libreoffice-gtk3`。