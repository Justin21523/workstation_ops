# H3-3c-2 階段 2A 驗收報告：步驟 0 音訊排雷 ＋ E2E-1／E2E-2 端到端實拍驗收

- **日期**：2026-12-06
- **工作目錄**：`/mnt/c/ai_projects/workstation_ops/h3_3c2/`
- **總渲染消耗**：**`73 / 75`**（E2E-1 `35` 次、E2E-2 `38` 次；全程 `OOM = 0`）
- **系統隔離狀態**：`ai-llm` = `iq3s`（`n_ctx=262144`）、全域 `prompt_compiler` = **`off`**、兩集測試 Episode（`15649bf0`、`7992de68`）已封存、公開 Discord 測試集外洩 **`0`**。

---

## 1. 步驟 0：0 渲染音訊排雷結論（`evidence/offsetfix_audio_audit.json`）

以 `ffmpeg silencedetect` 與 `250 ms` 音量包絡比對 `ep_c96ec5eb/clip_000002.mp4`、`flow_3turn_verify.mp4`、`flow_3turn_offsetfix.mp4` 與 `flow_3turn_fresh.mp4`：
- **確認新版 `episode_assembly.py` 無誤靜音 Bug（`NO_ASSEMBLY_BUG_CONFIRMED`）**。
- `flow_3turn_offsetfix.mp4` 的全部低音區段（`4.784–5.168s`、`6.460–7.184s`、`8.387–8.837s`）皆精準對應原片 `clip_000002.mp4` 自身說話停頓（`0.000–0.412s`、`2.451–3.180s`、`4.344–4.832s`）平移 `Clip 1 (4.4583s)` 之位置；尤其 `8.387–8.837s` 為原片唸完 `"alone."` 後本身之 `0.488s` 靜止區。加上舊重組片套用未含 `+5` 偏移之 `F_cut=124 -> mp4_cut=119 (4.9583s)`，僅餘 `0.0583s` 撞上 Clip 3 開頭 `0.15s` 進場空白形成 `9.001–9.562s` 連續低音。全新依 `F_cut_latent (+5)` 實拍之 `flow_3turn_fresh.mp4` 則無此問題。

---

## 2. 步驟 1：E2E-1（18 支）與 E2E-2（31 支）實拍量化驗收總表

### 2a. 兩集總覽與量化指標（區分首次渲染 vs 重抽後）

| 指標項目 | E2E-1（《The Bottle》，18 支） | E2E-2（髒格式壓測，31 支 = 30 有聲 + 1 無聲反應） |
|---|---|---|
| 自動登錄 `draft` 場景 | `rocky_cove_sunset`, `marta_farmhouse_kitchen` | `abandoned_warehouse_dusk`, `martas_kitchen_night` |
| 幀數預算與結構 | 18/18 `<= 141`f；16 次 `5/5`、1 次跨場 `START` | 31/31 `<= 141`f；28 次同場景續拍（27x `5/5` + 1x silent `22/22`）、1 次跨場 `START` |
| 實際總渲染次數 | `35` 次（首次 18 + 重抽 17） | `38` 次（首次 31 + 重抽 7） |
| 首次渲染 平均 / 加權 CER | `0.2153` / `0.0583`（#10 首次幻聽 3.875） | `0.0047` / `0.0063` |
| **重抽後 平均 / 加權 CER（門檻 `<= 0.10`）** | **`0.0` / `0.0`（PASS）** | **`0.0047` / `0.0063`（PASS）** |
| 首次渲染 逐字完整率（`words_complete` / `text=PASS`） | `18/18` (`100%`) / `15/18` | `29/30` (`96.7%`) / `25/30` |
| **重抽後 逐字完整率（`words_complete` / `text=PASS`）** | **`18/18` (`100%`)** / `16/18`（#6, #13 `cer=0.0` 但環境 VAD 浪聲判 `FAIL_EXTRA_SPEECH`, `words=[]`） | **`29/30` (`96.7%`)** / `28/30`（#3 漏尾詞 `'twenty'` `cer=0.12`；#8 `cer=0.0` 非字 VAD 雜音 `0.43s` `FAIL_EXTRA_SPEECH`） |
| `>= 1.3s` 台詞 3 人聲紋正確率（首次 → 重抽後） | `14/14 (100%)` → **`14/14 (100%)`** | `29/29 (100%)` → **`30/30 (100%)`** |
| 嘴型 `FAIL_WRONG_MOUTH`（首次 → 重抽後） | `7` → **`5`**（全數發生於 3 人同場廚房戲 `marta_farmhouse_kitchen` 的 `s3` Marta） | `0` → **`0`（PASS 29 + human_review 1）** |
| 成片總幀數 / 片長 | `1503` frames / `62.625s` | `3189` frames / `132.875s` |
| **音畫總長差（門檻 `<= 15 ms`）** | **`-0.326 ms`（PASS）** | **`-0.977 ms`（PASS）** |
| 逐幀間隔異常 `> 5 ms` | **`0`（PASS）** | **`0`（PASS）** |
| 連續重複幀檢查（`framemd5`） | 片段內部 `0` 卡幀；Join #13 接點尾首重疊 `1` 幀 (`1176==1177`) | 片段內部 `0` 卡幀；Joins #13/#25/#26 尾首靜態銜接各 `1` 幀 (`1265, 2659, 2795`) |
| 同場景 `h3-join-qc --preview` 通過率 | `11 / 16` (`68.8%`；3 次 3 人側臉 `cast_change`、2 次 `mouth_jump` `0.0477/0.1244`) | **`27 / 29` (`93.1%`)**（#1 `mouth_jump=0.0666`、#28 `cast_change` `s1` 側臉重現） |

### 2b. E2E-2 髒格式隔離與特殊音效驗證
- **`NARRATOR:` 隔離**：全集 30 支有聲 ASR 轉錄 **0 句**出現旁白內容（第 27 支轉為無聲動作鏡頭 `asr=""`）。
- **舞台指示隔離**：`(whispers nervously, looking over his shoulder)` 等 **0 句**被唸出。
- **非語言人聲（Clip #7 `*laughs*`, `*sighs*`）**：`cer = 0.0`（`'that was different'`），ASR 實測 VAD 區間 `[[0.61, 1.25], [1.51, 2.88], [4.03, 4.96]]`——台詞於 `4.03–4.96s` 發音，前方 `0.61–1.25s` 與 `1.51–2.88s` 確實捕捉兩段無字人聲氣音發聲。
- **義大利語（Clip #9 `"Silenzio, Bruno!"`）**：實測 ASR 為 `'There is no just business with Bruno. Silencio, Bruno. Remember?'`（`cer = 0.02`, `text=PASS`, `voice=PASS`, `mouth=PASS`, `join=PASS`）。

---

## 3. 本階段修補之生產管線漏洞與已知邊界

在端到端實戰中即時抓出並透過 `h3-apply-patch` 修補 3 項實務跨場／重抽相容問題（皆不影響開關 `off` 路徑，並於本機 `ws/patches` 留下 3 筆未 push commit，同步納入 [`h3-3c2-phase1-undo.sh`](file:///mnt/c/ai_tools/agent/h3-3c2-phase1-undo.sh)）：
1. **`ee8a6ba` (`h3_3c2_cross_scene_temporal`)** + **`eb91ab2` (`_v2`)**：修正跨場景 `NEW_SCENE_REESTABLISH` 時前場景 `sunset` 結尾狀態殘留觸發 `FUTURE_TEMPORAL_CONTEXT_LEAK`，同時確保後續 `SAME_SCENE_CONTINUATION` 完整保留前鏡結尾證據。
2. **`a4e1c4c` (`h3_3c2_cross_scene_temporal_v3`)**：允許不同說話者呼應同一短句（如 E2E-1 #14 `s1: "WHAT?!"` -> #15 `s2: "WHAT?!"`），同說話者重複依舊阻擋。
3. **已知邊界（留待後續／階段 2B 注意）**：
   - `script_ingestion.py` 建立單一 Scene 之預設 `Beat.max_clip_budget = 7`，本次長 Beat（11 支與 27 支）係透過 Story API `PATCH /story/beats/{id}` 調高上限，建議進入 6 分鐘長片前讓 `ingest_script_for_episode` 自動設為 `>= len(beat_clips) + 2`。
   - **3 人同框時 `marta_test` (`s3`) 嘴型檢出**：E2E-1 第 8/12/13/16/18 支皆為 `marta_farmhouse_kitchen` 3 人同場戲中 `s3` 發言，雖台詞與聲紋 100% 正確，但背景另兩位角色嘴部微動幅度高於 `s3` 導致 `h3-speaker-qc` 判為 `FAIL_WRONG_MOUTH`；反觀 E2E-2 Scene 2 僅 2 人同場（`s1 + s3`）時 `marta_test` `FAIL_WRONG_MOUTH = 0`。

---

## 4. 交付清單

- 成片預覽：[`E2E1_the_bottle.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/previews_stage2a/E2E1_the_bottle.mp4)、[`E2E2_dirty_script.mp4`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/previews_stage2a/E2E2_dirty_script.mp4)
- 截圖總表：[`stage2a_keyframes_joins_sheet.png`](file:///mnt/c/ai_projects/workstation_ops/h3_3c2/evidence/stage2a_keyframes_joins_sheet.png)
- 審看包：見最新時間戳 `~/Downloads/h3_3c2_stage2a_review_<ts>/`（待 Justin 實看 E2E-1 與 E2E-2 成片後，由總指揮裁示進入階段 2B）。
