# H3-3c-2 階段 1 結案報告：0 渲染修補組片卡幀與音畫同步 ＋ Cydonia→q6 端到端乾跑預檢

- **日期**：2026-12-05
- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2/`
- **全域 `prompt_compiler` 開關**：維持 **`off`**
- **ComfyUI 影片渲染消耗**：**`0`**（全程零 GPU 渲染）
- **Discord 外洩**：**`0`**（乾跑於隔離 `/tmp/` SQLite 複本執行且強制停用所有外部通知，`discord_before=2033`、`discord_after=2033`、`discord_delta=0`）
- **系統目前狀態**：`ai-llm` 已切回 **`iq3s`**（`n_ctx=262144`）、`hermes-gateway` = `active`、`h3-studio` = `ok`（`version=0.1.30`, `alembic_version=j9k0l1m2n3o4`）、`ai-comfyui` 佇列空（`queue_running=[]`, `queue_pending=[]`）、`h3_test_flag` 空。

---

## 一、步驟 1：組片卡幀與音畫不同步診斷與修補（`h3_3c2_av_sync`，`70fb13f`）

### 1.1 實測根因（`evidence/av_sync_diagnosis.json`）
1. `episode_assembly.py` 原先 `_export` 使用非整數秒 `-ss`/`-to`（例如 `0.716s`、`0.748s`）搭配 `-vf ...fps=24`，造成單片視音起點對齊誤差（最高達 `34ms`）與 AAC 容器四捨五入漂移。
2. `_level_and_crossfade` 讀取中間 AAC `.mp4` 的 `format.duration` 累加計算 crossfade 偏移，使容器 padding 誤差累積（例如 `P7_99601` 第 1–3 支累積 `-19.33ms`），並因二次 AAC 重編碼產生 `-0.021333s` priming offset。

### 1.2 修補實作與回歸測試
- 修改 `/mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/production/episode_assembly.py`：
  - 新增 `_exact_video_frames` / `_stream_fps` / `_snap_trim_frames` 並以整數幀計算視訊長度。
  - 單片轉為無損音視 `.mov`（視訊 `fps=24,trim=start_frame:end_frame,setpts=N/(24*TB)` + `-video_track_timescale 12288`；音訊精確對齊 `exact_frames * 2000` PCM 樣本並於 `loudnorm` 後加 `aresample=48000`）。
  - crossfade 後統一於最終輸出做**單次** AAC 編碼。
- 新增測試 `backend/tests/test_h3_3c2_av_sync.py`，經 `/mnt/c/ai_tools/agent/h3-apply-patch h3_3c2_av_sync` 套用（備份 `/mnt/backup6tb/h3_3c2_av_sync_h3patch_20261205_225406`），本地提交 `ws/patches` **`70fb13f`**（未 push）。

### 1.3 零渲染重組前後 `ffprobe` 量化對照（`evidence/av_sync_after.json`）

| 預覽片 | 修補前 A/V 差 | 修補後 A/V 差 | 幀數 / 時長（視訊 vs 音訊） | 幀間隔 >5ms 異常 | 輸出路徑 |
|---|---:|---:|---|---:|---|
| `P4_99601_syncfix.mp4` | `-11.33 ms` | **`+0.34 ms`** | `673f` / `28.0413s` vs `28.0410s` | `0`（dup=0） | `previews_syncfix/P4_99601_syncfix.mp4` |
| `P4_99701_syncfix.mp4` | `+20.00 ms` | **`+0.00 ms`** | `663f` / `27.6250s` vs `27.6250s` | `0`（dup=0） | `previews_syncfix/P4_99701_syncfix.mp4` |
| `P7_99601_syncfix.mp4` | `-14.00 ms` | **`+0.34 ms`** | `463f` / `19.2913s` vs `19.2910s` | `0`（空景靜態dup=5） | `previews_syncfix/P7_99601_syncfix.mp4` |
| `P7_99701_syncfix.mp4` | `+20.00 ms` | **`+0.33 ms`** | `449f` / `18.7083s` vs `18.7080s` | `0`（空景靜態dup=4） | `previews_syncfix/P7_99701_syncfix.mp4` |

---

## 二、步驟 2：Cydonia → q6 真實端到端乾跑與缺口修補（`h3_3c2_e2e_planner`，`49a1170`）

### 2.1 過程中實測揭露與排除之問題（非假測、實跑抓出）
1. **R9700 Vulkan RADV 驅動衝突排除**：Ubuntu 26.04 系統 `/etc/ld.so.conf.d/20-amdgpu.conf` 讓 `/opt/amdgpu/lib/x86_64-linux-gnu/libdrm_amdgpu.so.1`（`2.4.125`）搶先 Mesa `26.2.4` 載入，導致 `ai-llm cydonia` 與 `q6` 無法辨識 `Vulkan0`。不更動任何系統 `/etc` 設定，僅於使用者層 systemd drop-in（`~/.config/systemd/user/ai-llm-cydonia.service.d/20-radv-libdrm.conf` 與 `ai-llm-q6.service.d/20-radv-libdrm.conf`）加入 `Environment=LD_LIBRARY_PATH=/usr/lib/x86_64-linux-gnu` 即恢復正常（`cydonia` 19.5s 啟動、`q6` 16.8s 啟動）。
2. **`llama.cpp` b9235 GBNF Grammar 複雜度與 Qwen `<think>`**：`ScriptIngestionPlan` 初始帶有 `min_length`/`max_length`（`char{1,2000}`），觸發 `q6` `error parsing grammar: number of rules ... exceeds sane defaults`。改用純字串屬性並強化 `_decode_json_object` 剝離 `<think>...</think>` 後即穩定通過。
3. **必填 `dialogue_turns` 與無空格破折號斷句**：初版 `ExtractedScriptClip.dialogue_turns` 設為可選時，`q6` 於 E2E-2 曾略過台詞陣列；將 `dialogue_turns`、`intentional_vocal_events`、`narration_notes`、`present_subject_keys` 設為 schema 必填，並修補 `turns.py` 支援無空格 `—`（例如 `"take from me—this fire inside"`）與事件計數配額後，E2E-2 完整保留全數台詞並精準切分。

### 2.2 補丁內容（`h3_3c2_e2e_planner`，`49a1170`）
- 新增 `/mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/dirty_script_sanitizer.py`：通用髒格式台詞清洗與分流（移除句內 `(...)`/`[...]`/`*...*` 舞台指示與人聲標籤並轉入 `performance_intent`/`actions`/`intentional_vocal_events`；過濾 `Narrator:` / 旁白；支援單人聲紋歸屬補全與聯名角色解析；原字詞保留含義語 `"Silenzio, Bruno!"`）。
- 新增 `/mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/script_ingestion.py`＋API `POST /api/v1/planning/episodes/{episode_id}/ingest-script`：經由 `PlanningService.propose_structured`（實連 `127.0.0.1:8080/v1` `q6`）抽取結構化場景並自動以 `source_note="draft: ..."` 登錄至 `prompt_scenes`（無需修改 SQLite DDL，維持 `j9k0l1m2n3o4`），建立 `Act/Scene/Beat/Clip`，並套用 `r5-v3.4` 展開（同場景 `SPEAKER_FIX / 5`、跨場景 `START / 0`）與 `compile_checked` 驗證。
- 更新 `planning/service.py`（`_deterministic_pre_validation_normalization` 接入通用台詞清洗、`propose_structured` 支援 `max_tokens` 與詳細錯誤回報）、`h3_prompt_v3/turns.py`（無空格 `—` 與事件時間預算）與 `api/routes/prompt_v3.py`（`PromptScene` 序列化暴露 `status: "draft" | "approved"`）。
- 新增單元測試 `backend/tests/test_h3_3c2_e2e_planner.py`，全套回歸 `69 passed, 1 warning in 11.06s`（`CUDA_VISIBLE_DEVICES=""`）。

### 2.3 真實 Cydonia → q6 乾跑實測結果（`evidence/e2e_stage_b_result.json`）

| 測試項目 | 劇本產生 (`cydonia`) | 規劃編譯 (`q6`, `--dry-run`) | 場景自動登錄 (`draft`) | 展開 Clip 數 | 轉場分流 (`5/5` / `START`) | 關鍵檢查與結果 |
|---|---|---|---|---:|---|---|
| **E2E-1**（1 句靈感） | 16.4s / 1695 chars (`e2e1_script.txt`) | 37.80s | `2` (`rocky_cove_sunset`, `marta_s_farmhouse_kitchen`) | **17** | `15` 次 `5/5` / `1` 次 `START` | Schema/Compiler/Flat-keys 全過，`issues=[]`，**PASS** |
| **E2E-2**（髒格式壓測） | 41.9s / 2495 chars (`e2e2_dirty_script.txt`) | 34.08s | `2` (`abandoned_warehouse_district_late_evening`, `marta_kitchen_warm_cluttered`) | **22** | `20` 次 `5/5` / `1` 次 `START` | `Narrator:` 4 段過濾 0 入 `<d>`；括弧舞台指示 0 入 `<d>`；`['s2 laughs', 's2 sighs']` 抽離；`"Silenzio, Bruno!"` 保留；Alberto ~58/63 字獨白自動切分 `<=141` content frames；`issues=[]`，**PASS** |

---

## 三、交付物、備份與一鍵還原驗證

- **審看包**：`/home/justin/Downloads/h3_3c2_phase1_review_20261205_234950/`（14 檔：4 支 `_syncfix.mp4`、E2E-1 劇本與編譯摘要 `.md/.json`、E2E-2 髒劇本與清洗對照 `.md/.json`、`av_sync_diagnosis.json`、`av_sync_after.json`、`e2e_stage_b_result.json`、`README.txt`；`SHA256SUMS.txt` 全數 `OK`、秘密掃描 `0` 命中）。
- **本地 `ws/patches` commits（均未 push）**：
  - `70fb13f`（`h3_3c2_av_sync`，備份 `/mnt/backup6tb/h3_3c2_av_sync_h3patch_20261205_225406`）
  - `49a1170`（`h3_3c2_e2e_planner`，備份 `/mnt/backup6tb/h3_3c2_e2e_planner_h3patch_20261205_234137`）
- **一鍵還原腳本**：`/mnt/c/ai_tools/agent/h3-3c2-phase1-undo.sh`，已實跑 `--rehearse` 通過（確認快照 DB `alembic_version=j9k0l1m2n3o4`、`integrity=ok`，且雙 patch 反向套用後與 `b5c890a` 零差異）。
- **端到端測試工具（模型無關）**：`/mnt/c/ai_projects/workstation_ops/h3_3c2/scripts/run_e2e.py`（支援 `--writer-profile`、`--planner-profile`、`--restore-profile`、`--dry-run`）。
