# H3-3c-1 執行驗收報告：複雜對話與鏡頭／換場實拍壓測（P4–P7）＋ 本機 Memory 同步

- **日期**：2026-12-05
- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c1/`
- **全域開關**：`prompt_compiler` 維持 **`off`**
- **總渲染預算**：**`80 / 85`** 次（含早期 1 次前版測試失敗前渲染 + `P6`: 5、`P7`: 16 + 前測 4、`P4`: 24、`P5`: 30；全程 0 OOM）
- **安全紅線**：完全未碰 LoRA、RVC、原始參考音與 `ai-comfyui.service` 正式 unit；所有 CPU QC 強制 `CUDA_VISIBLE_DEVICES=""`。

---

## 0. 步驟 0：本機長期願景 Memory 同步
檢視既有 Claude 與 Hermes 本機記憶檔後（不動任何設定與 token），已採不破壞原條目方式追加「Hub-and-Spoke 多工獨立自主 Agent App 架構＋H3-3c 穩核心後回主線 M14～4-E 底座、底座後再獨立開案 H3 Studio 大改」共識於以下 3 檔：
1. `/home/justin/.claude/projects/-mnt-c-ai-projects-minimax-h3-comfyui/memory/MEMORY.md`（`-mnt-c-ai-projects-workstation-ops` 原先無獨立 memory 目錄，Workstation 與 H3 專案記憶集中於此）
2. `/home/justin/.claude/projects/-mnt-c-ai-projects-minimax-h3-comfyui/memory/project_roadmap_hub_spoke_2026_12_05.md`（新建）
3. `/home/justin/.hermes/memories/MEMORY.md`（依 Hermes `§` 分段格式追加於既有 AVL SIT 條目之後）

---

## 1. 步驟 1：0 渲染乾跑預檢與發現之真問題修補
在 `project.db` 臨時複本（`TestClient`、不送 ComfyUI）實跑 4 項情境乾跑時，真實抓出 3 項阻塞：
1. **3 人槽位與雙用場景衝突**：`luca-alberto-m5-locked` 預設僅含 `s1/s2`，致 `s3`（`marta_test`）觸發 `ACTIVE_SUBJECT_WITHOUT_PICTURE_AUTHORITY`；且 `harbor_test`/`kitchen_night_test` 原標為 `people_policy="empty"` 導致對話被擋。
2. **運鏡／切鏡與換場時間線**：`compiler._camera` 原未匹配 `"subtle pan"`；切換至 `kitchen_night_test` 因 `StoryPacket` 未同步 `PromptScene.time_of_day` 觸發 `FUTURE_TEMPORAL_CONTEXT_LEAK: night`；單支 `shot_plan="cut"` 未切為 `START`。
3. **`START` 片段接在空景後被誤攔**：P7 實測 Clip 3（新場 `START`）接在 Clip 2（`h3_empty_fl2va_i2v` 靜音空景）後，核准時因 [candidate_approval.py](file:///mnt/c/ai_projects/minimax-h3-comfyui/backend/src/h3_studio/production/candidate_approval.py) 未排除 `WorkflowMode.START` 而誤報 `RESTRICTED_CONTINUATION_SOURCE`。

### 已套用之最小 H3 Patch（本機 `ws/patches`，未 push；僅影響開關開啟 `v3` 之測試）
- **場景屬性更新**：將 `harbor_test`（沿用 `352a6369`）與 `kitchen_night_test`（沿用 `162fcd27`）的 `people_policy` 透過 API 改為 `cast_only`並保留 `empty_plate_reference_id`（`harbor_empty` 維持 `empty` 不變）。
- **Patch 1：`h3_3c1_multi_cast`（commit `c5b0538`）**：`v3` 自動補齊 `PromptCharacter`/`VoiceProfile` 之第 3+ 角色圖音槽位、支援具 `empty_plate_reference_id` 且無角色之 `cast_only` 空景自動路由 `h3_empty_fl2va_i2v`、擴充 `subtle/gentle/smooth pan` 與 `shot_plan="cut"` 寫入、同步 `PromptScene` 時間光照至 `StoryPacket`；相關 71 項 pytest 全數通過（`71 passed`）。
- **Patch 2：`h3_3c1_start_approval`（commit `b979aef`）**：核准 `WorkflowMode.START` / `NEW_SCENE_REESTABLISH` 時略過前支潛在靜音 `RESTRICTED_CONTINUATION_SOURCE` 檢查（`CONTINUE`/`SPEAKER_FIX` 維持嚴格檢查）；相關 59 項核准與多角色回歸測試通過（`59 passed`）。
- **乾跑復驗**：[dry_run_preflight.json](file:///mnt/c/ai_projects/workstation_ops/h3_3c1/evidence/dry_run_preflight.json) 4 項情境全數 `ok=true`，確認寫出 `ref_images.ref_image_0/1/2`、`ref_audios.ref_audio_0`、`h3_empty_fl2va_i2v`＋`53104` 首幀、`slow push-in + subtle pan + cut`，與 `"Silenzio, Bruno!"` 笑聲事件對齊。

---

## 2. 步驟 2–3：P4～P7 完整門檻對照表（第一次渲染 vs 重抽後）

| 組別 | 規模（Episodes / 基礎片段 / 實際總渲染） | 時期 | 文字 PASS & 完整句 | CER 平均 / 最大 | 聲紋正確率（≥1.3s） | 嘴型 `FAIL_WRONG_MOUTH` | 同場景接點 `FAIL_JOIN` | 空景無人（最大人體高度） |
|---|---|---|---|---:|---:|---:|---:|---|
| **P4（三人輪流＋動態站位）** | 2 / 12 / 24 | **第一次** | 8/12（完整 9/12） | 0.0370 / 0.200 | **12/12 (100%)** | **0** | 5/10 | n/a |
| **P4（三人輪流＋動態站位）** | 2 / 12 / 24 | **重抽後** | 8/12（完整 9/12） | 0.0668 / 0.283 | **12/12 (100%)** | **0** | 4/10 | n/a |
| **P5（7 輪短句高頻來回）** | 2 / 14 / 30 | **第一次** | **14/14（完整 14/14）** | 0.0075 / 0.105 | 11/12 (91.7%) | **0** | 8/12 | n/a |
| **P5（7 輪短句高頻來回）** | 2 / 14 / 30 | **重抽後** | 12/14（完整 **14/14**） | 0.0274 / 0.278 | 11/12 (91.7%) | **0** | 6/12 | n/a |
| **P6（笑嘆聲＋`"Silenzio, Bruno!"`）** | 2 / 4 / 5 | **第一次** | **4/4（完整 4/4）** | **0.0000 / 0.000** | **4/4 (100%)** | 1（`P6_99401 c1`） | **0/2** | n/a |
| **P6（笑嘆聲＋`"Silenzio, Bruno!"`）** | 2 / 4 / 5 | **重抽後** | **4/4（完整 4/4）** | **0.0000 / 0.000** | **4/4 (100%)** | **0** | **0/2** | n/a |
| **P7（跨場換光＋切鏡＋2→3進場）** | 2 / 10（8對話+2空景）/ 16 | **第一次** | **8/8（完整 8/8）** | 0.0065 / 0.026 | **8/8 (100%)** | **0** | 1/2（跨場cut `SKIP`） | COCO **0.0**（CLIP 誤報 2/2） |
| **P7（跨場換光＋切鏡＋2→3進場）** | 2 / 10（8對話+2空景）/ 16 | **重抽後** | **8/8（完整 8/8）** | 0.0065 / 0.026 | **8/8 (100%)** | **0** | 1/2（跨場cut `SKIP`） | COCO **0.0**（CLIP 誤報 2/2） |

> 註：P5 另含 2 支 `< 1.3s` 極短台詞（`What did you find?` `1.28s` 歸類 `human_review`，其中 `P5_99501 c2` margin `0.335` 仍正確指向 `alberto`）。

### 未達標項目與誠實根因分析（不美化、真實呈現）
1. **P6 全面達標**：實際聽審 `P6_99401.mp4` 確認 `"Don't worry, Silenzio, Bruno!"` 後明確發出自然笑聲、Clip 2 開口前有真實輕嘆氣，兩段皆未漏字或誤觸 `FAIL_EXTRA_SPEECH`，`CER = 0.000`、3 人聲紋 4/4 正確、重抽後嘴型 0 錯、接點 2/2 PASS。
2. **P7 跨場視覺完全成功，但卡在兩個工具端問題**：
   - **視覺結果**：目視五格條帶（[P7_99401_strip.jpg](file:///mnt/c/ai_projects/workstation_ops/h3_3c1/sheets/P7_99401_strip.jpg)、[P7_99501_strip.jpg](file:///mnt/c/ai_projects/workstation_ops/h3_3c1/sheets/P7_99501_strip.jpg)）確認「日間港口 2 人（推軌＋轉身）→ 夜間暖燈廚房空景（確實 0 人）→ `kitchen_night_test` START（Luca＋Marta）→ 切鏡 `shot_plan="cut"`（Alberto 進場 2→3 人）→ 3 人續拍」畫面連貫、站位與燈光切換準確。
   - **異常 1（空景誤報＋靜止畫面凍結檢查）**：Clip 2 廚房空景 COCO `largest_person_height = 0.0`（完全無人），但低解析（`736×416`）暖燈桌椅銅鍋使 `open_clip` 仍誤判 `cartoon character`（`clip_pos=0.9868`）；同時因靜態桌面 I2V 幀差過小，觸發 `episode_assembly` 的 `ffmpeg freezedetect`（`critical_failures: ["clip 2 has freeze events"]`），使正式組片未輸出預覽 MP4。本輪已從已核准之 5 支 canonical 片段依完全相同的 `trim` 切點縫合出 `P7_99401_canonical_preview.mp4` 與 `P7_99501_canonical_preview.mp4` 收錄於審看包。
   - **異常 2**：`P7_99501 clip 5` 同場接點出現 `mouth_jump=0.0563 > 0.045`（`scene_sim=0.9945, shift=0.0452`）。
3. **P4 文本與 3 人動態站位發現**：
   - `P4` Clip 5（Luca 連講第 2 句 `CONTINUE (22/22)`）兩次 seed 皆在續拍交界出現 **`FAIL_HEAD_DROP`**（吞掉句首 `"We will"`），與 H3-3b4/3b5 觀察一致：**長脈絡 `CONTINUE (22/22)` 較 `SPEAKER_FIX (5/5)` 更容易吞句首詞**。
   - `P4_99401 c6` 的 `FAIL_EXTRA_SPEECH` 實為寫法差異誤殺（台詞寫 `"Alright"`，Whisper 轉寫為兩詞 `"All right"`）。
   - `P4_99401 c3` 出現 `shift=0.265 > 0.12`，主因本測試刻意要求角色進行 `left ↔ center` 大幅動態走位；另 `P4_99501 c4–c6` 接點出現 `mouth_jump` `0.0615..0.0793 > 0.045`。
4. **P5 高頻短句發現**：
   - 第一次渲染 14 支全部逐字完整通過；僅 1 支短句 `P5_99401 c5`（`1.6s`, `"Because supper is ready."`）出現 Alberto 被判近似 Luca 聲紋（`alberto=0.127, luca=0.313, margin=-0.186`）。
   - `h3-join-qc` 在 **3 人同框（`736×416` 遠景小臉）** 時較易於單一邊界幀漏檢 1 張側臉（如 `cast_change(missing=['s3'])`、`appeared=['extra_3']`）；實際檢視組片預覽 `P5_99401` 接點 `6/6 PASS` 且 [h3_3c1_cross_and_3cast_joins.jpg](file:///mnt/c/ai_projects/workstation_ops/h3_3c1/sheets/h3_3c1_cross_and_3cast_joins.jpg) 視覺接點平滑。

---

## 3. 「雙嘴微動」觀測清單（所有 `human_review` 且 `others >= 0.015` 片段）
依據要求完整列出全部 7 筆（橫跨首次與重抽嘗試，包含 4 筆最終採用與 3 筆過程嘗試）：

| Case / Clip / Attempt | 是否最終採用 | Candidate ID | 預期說話者 | `own`（預期者動幅） | `others`（他人動幅） | 判定說明 |
|---|---|---|---|---:|---:|---|
| `P6_99501` c2 attempt 0 | 是 | `fab826cf-0261-4496-9550-e1c4edbd69c6` | `s3` | `0.01144` | `0.01576` | `the expected mouth moves, but not clearly the most` |
| `P4_99401` c6 attempt 2 | 是 | `ee1cb966-1323-4b6a-8f2a-c5840d7e85c8` | `s3` | `0.02800` | `0.02750` | `the expected mouth moves, but not clearly the most` |
| `P5_99401` c3 attempt 2 | 是 | `b4387de8-0273-4d71-85ac-b765ea3529e0` | `s3` | `0.02263` | `0.01872` | `the expected mouth moves, but not clearly the most` |
| `P5_99401` c5 attempt 1 | 否 | `ff182090-8bf6-4af3-80d2-ed1636eaa49c` | `s2` | `0.02161` | `0.01995` | `the expected mouth moves, but not clearly the most` |
| `P5_99401` c6 attempt 0 | 否 | `7dd30cc1-74e4-4f89-bd99-47f3fb9eeeb1` | `s3` | `null` | `0.03508` | `expected speaker or a second face was not tracked` |
| `P5_99401` c6 attempt 1 | 否 | `271e76b3-9b9e-476e-a4bf-ee949f8f0dc2` | `s3` | `null` | `0.04407` | `expected speaker or a second face was not tracked` |
| `P5_99401` c6 attempt 2 | 是 | `3d8ccc81-ddc4-46b8-ac8f-31216c0edcaa` | `s3` | `null` | `0.02546` | `expected speaker or a second face was not tracked` |

---

## 4. 靜默隔離、安全驗證與 H3 對接點
- **Discord 外洩稽核**：跑前 `426` 則（H3-3c-1 patch 後基準），80 次渲染與 8 個測試 episode（均已於測試結束即刻封存，未留未封存測試 episode）全數結算後仍為 **`426`** 則（**增量 `0`**）；所有 H3-3c-1 episode 發送之公開 Discord 筆數 = **`0`**。
- **系統狀態**：`oom_count = 0`；全域開關維持 `off`；H3 測試集含 `test_h3_3c1_multi_cast.py`、`test_h3_3c1_start_approval.py` 與開關 off 回歸測試皆正常通過。
- **H3 對接點**：
  - **Git / `ws/patches`（未 push）**：HEAD **`b979aef`**（`h3_3c1_start_approval`），前一筆 **`c5b0538`**（`h3_3c1_multi_cast`），基準 **`7d2f21a`**（`h3_3c0_test_guard`）。
  - **DB Schema**：未做 Alembic 遷移，維持 **`j9k0l1m2n3o4`**。
  - **一鍵還原腳本**：[h3-3c1-undo.sh](file:///mnt/c/ai_tools/agent/h3-3c1-undo.sh) 已實跑 `--rehearse` 通過（DB 快照 `integrity=ok`、依序反向套用兩筆 patch 精準回到 `7d2f21a`）。
