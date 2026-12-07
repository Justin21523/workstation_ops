# H3-3c-2 階段 2A+ 驗收報告：電影鏡頭語言與運鏡庫 ＋ 跨場轉場呼吸修補 ＋ 實拍驗證

- **日期**：2026-12-06
- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2_cam/`
- **`ws/patches` 新增本機 commit（未 push）**：
  - `97780af`（`h3_3c2_cinematic_camera`）：完整電影鏡頭詞庫、`NEW_SCENE_REESTABLISH` 起手視覺緩衝與幀預算、`episode_assembly.py` 跨場前後留白與 `fade_black`／`dissolve`／`hard_cut`、`Beat.max_clip_budget` 自動擴容。
  - `d78410e`（`h3_3c2_cinematic_camera_v2`）：升級 `script_ingestion.py` 拆場節奏（1–2 台詞/Clip＋自動多鏡頭覆蓋）。
  - `fb11021`（`h3_3c2_cinematic_camera_v3`）：強化 `director.py` 辨識 `handheld`／`drift`／`pull focus` 與底線運鏡詞。
- **總渲染消耗**：**`17 / 32`**（Showcase A `8` 次、Showcase B `9` 次；全程 `OOM = 0`）
- **系統隔離狀態**：`ai-llm` = `iq3s`（`n_ctx=262144`）、全域 `prompt_compiler` = **`off`**、兩支展示 Episode（`015fecfb-d36f-4733-9dc9-7dd5925fcb04`、`57d9c746-a1e8-4836-824b-9c252e962061`）與乾跑 Episode（`2a21c45e-6756-4245-8c51-ba69de5d4229`）已封存、本階段公開 Discord 外洩 **`0`**。

---

## 1. 步驟 1：E2E-2 雜音排雷與 Best-of-N／預算邊界修補（0 渲染）

- **雜音查核（[`e2e2_gibberish_audit.json`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/evidence/e2e2_gibberish_audit.json)）**：
  - **Clip #3（`d0625621`／`d0d2eb48`）**：原台詞 `"twenty minutes."` 被 Whisper 正規化轉寫為 `"20 minutes."`，觸發 `dlg_align` `tail_missing=["twenty"]`（`cer=0.12`, `FAIL_TAIL_DROP`, `vad_sec=0.21s/0.19s`），實際無含糊亂語。
  - **Clip #8（`e54f9318`／`fda92f16`）**：確認為「**台詞後非字雜音／含糊尾音落入成片切點內**」——兩次嘗試雖 `cer=0.0`，但 `"business."`（`4.28s` 結束）後均有 **`vad=[4.23, 4.96]`（`vad_sec=0.42s / 0.43s >= 0.35s`、`FAIL_EXTRA_SPEECH`）**，且因 `F_cut=124 -> trim_cut_mp4_frames=119 (4.9583s)` 而完整播進 E2E-2 成片，吻合 Justin 回饋「中間有一小句像亂講」。
- **工具強化**：
  - [`h3-qc-autoreroll`](file:///mnt/c/ai_tools/agent/h3-qc-autoreroll)（已備份 `.bak_h3_3c2_cam`）：`score_attempt()` 將非空景 `vad_sec >= 0.35s` 額外雜音／亂語與漏字設為最高懲罰階層（`t_rank=0`），優先淘汰含糊亂語。
  - [`script_ingestion.py`](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/planning/script_ingestion.py)：自動設定 `Beat.max_clip_budget = max(7, len(beat_clips) + 2)`，避免長 Beat 被預設 7 截斷。

---

## 2. 步驟 2：`E2E-1` 經新版 `q6` 0 渲染乾跑鏡頭分佈（已即時切回 `iq3s`）

完整逐鏡明細見 [`e2e1_cinematic_dryrun.md`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/evidence/e2e1_cinematic_dryrun.md)（Episode `2a21c45e`，展開 `21` 支 Clip，`validation.issues=[]`，`discord_delta=0`）：
- **景別（`6` 種）**：`medium_close_up (7)`、`medium (5)`、`close_up (3)`、`wide (2)`、`medium_wide (2)`、`over_the_shoulder (2)`
- **角度（`4` 種）**：`eye_level (15)`、`over_the_shoulder (3)`、`low_angle (2)`、`high_angle (1)`
- **運鏡（`9` 種）**：`push_in (6)`、`gentle_handheld (3)`、`orbit_left (3)`、`static (3)`、`pan_right (2)`、`pull_out (1)`、`tracking (1)`、`tilt_up (1)`、`tilt_down (1)`
- **跨場轉場**：Clip #1 `rocky_cove_sunset` (`fade_black`)、Clip #10 `marta_farmhouse_kitchen` (`dissolve`)

---

## 3. 步驟 3：Showcase A 與 Showcase B 實拍量化驗收

| 指標項目 | Showcase A（6 支同場景運鏡與走位壓測） | Showcase B（5 支跨場景轉場呼吸壓測） |
|---|---|---|
| Episode ID（已封存） | `015fecfb-d36f-4733-9dc9-7dd5925fcb04` | `57d9c746-a1e8-4836-824b-9c252e962061` |
| 場景與接續結構 | `harbor_test`；Clip 1 `START` + Clips 2–6 `SPEAKER_FIX (5/5)` | `harbor_test` (`START` + `5/5`) -> `fade_black` -> `kitchen_night_test` (`START` + 2x `5/5`) |
| 運鏡／景別覆蓋 | `wide+push_in` → `medium+tracking` → `medium+orbit_left`(3人) → `close_up+push_in` → `low_angle+tilt_up` → `wide+pull_out` | `medium_wide+gentle_handheld` → `medium+pull_out` → `fade_black` → `wide+push_in` → `over_the_shoulder+push_in` → `medium_close_up+orbit_right` |
| **實際渲染次數（總 Cap 32）** | **`8` 次**（#1:1, #2:3, #3:1, #4:1, #5:1, #6:1） | **`9` 次**（#1:2, #2:1, #3:2, #4:1, #5:3） |
| **重抽後 CER / 逐字完整** | **`0.0`（6/6 `text=PASS`）** | **`0.0`（5/5 `text=PASS`）** |
| **3 人聲紋 QC** | **`6 / 6 PASS (100%)`** | **`5 / 5 PASS (100%)`** |
| **嘴型 QC** | `5 PASS + 1 human_review (#3)`、`FAIL_WRONG_MOUTH = 0` | `2 PASS + 2 human_review (#3,#4) + 1 FAIL_WRONG_MOUTH (#5 dark 3-cast)` |
| **同場景接點（單支無損）** | **`5 / 5 PASS (100%)`**（`sim 0.979–0.994`, `shift<=0.0146`） | **`3 / 3 PASS (100%)`**（`sim 0.977–0.988`, `shift<=0.0016`, `mj<=0.0203`） |
| **成片 `h3-join-qc --preview`** | **`5 / 5 PASS (100%)`**（`sim 0.9509–0.9799`, `mj<=0.0429`） | **`2 / 3 PASS (66.7%)`**（#2 暗場 OTS `crf=28` 預覽誤檢 `s1 mouth_jump=0.1019`） |
| **跨場出畫／進場呼吸緩衝** | 開場 Clip #1 進場緩衝 **`0.898s`**（完整保留） | #2 尾端餘韻 **`+0.550s`**；`fade_black` 黑幕停頓 **`4f (0.167s)`**；#3 進場視覺緩衝 **`0.800s`**（`speech_in=0.994s`, `trim_start=0.194s`） |
| **成片總幀 / 片長 / A/V 差** | `713`f / `29.7083s` / **`0.333 ms`**（`>5ms` 異常 **`0`**） | `568`f / `23.6667s` / **`0.667 ms`**（`>5ms` 異常 **`0`**，`blackdetect=1`） |

---

## 4. 交付與還原查驗

- **一鍵還原腳本**：[`h3-3c2-cam-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-cam-undo.sh)（`--rehearse` 實測通過：DB `j9k0l1m2n3o4`、`integrity=ok`、3 筆補丁乾淨反向退回 `a4e1c4c`）。
- **成片與圖表**：[`Showcase_A_camera_moves.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/previews/Showcase_A_camera_moves.mp4)、[`Showcase_B_transitions.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/previews/Showcase_B_transitions.mp4)、[`camera_motion_contact_sheet.png`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2_cam/evidence/camera_motion_contact_sheet.png)。
