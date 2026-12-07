# H3-2 報告：H3 台詞亂碼根因實驗室

日期：2026-12-03　範圍：唯讀追查 + 直接對 ComfyUI 做對照實驗；**未改 H3 程式、未進 H3 資料庫**（實驗前後 candidates 皆為 137 筆、最新建立時間 12-02 14:45）。測試旗標全程啟用並已清除；未發任何公開頻道訊息；未動 RVC/LoRA/模型。

## 一、結論（先講重點）

**亂碼的主因是「台詞講完之後，START 流程還有一大段沒人管的空檔」：** EP7 的台詞只佔約 1.6 秒，但片長固定 5.17 秒，模型在剩下的 3.5 秒空檔裡自己「補話」。把片長縮到 3.04 秒（只改這一個參數）就從 87% 亂碼降到 0%；同樣的台詞放進有 22 幀音訊 context 的 CONTINUE 流程（空檔被先前內容佔掉）也是 0%。

**一個已驗證、可落地的修法（C7）**＝官方風格精簡 prompt（含台詞後的明確收尾段）＋片長 3.04 秒，**保留參考音訊**：
- 8 個全新 holdout seed：**8/8 PASS**（基線同一批 seed 為 1/8），平均多出字數 0.0（基線 47.1）。
- 回歸 EP6 clip1：4/4 PASS（基線 2/4）。
- 渲染時間中位數 57 秒（基線 90 秒）。
- 達到門檻：有效（≥4/8 FAIL→PASS 且無退步）、holdout ≥6/8。

## 二、對照實驗結果（8 個固定 seed：#75–#80 的 6 個 + 2 個新）

評分：`h3-dialogue-qc --file --expected`（CPU、cpu_threads=8）。PASS＝CER≤0.15 且多出字≤8。

| 條件 | 改動（只改一項） | PASS | WARN | FAIL | 亂碼率 | 平均多出字 | 同 seed FAIL→PASS | PASS→FAIL | 判定 |
|---|---|---|---|---|---|---|---|---|---|
| C0 | 基線（#79 api_prompt） | 1 | 0 | 7 | 87% | 48.4 | — | — | — |
| C1 | 極簡 prompt＋結尾寫「之後一片安靜」 | 0 | 0 | 8 | 100% | 30.4 | 0 | 1 | 設計缺陷※ |
| C1m | 真正極簡 prompt（只留主體定義＋一句台詞） | 0 | 0 | 8 | 100% | 47.6 | 0 | 1 | 無效 |
| C2 | 參考音訊換成 2.7 秒平靜片段 | 0 | 0 | 8 | 100% | 51.1 | 0 | 1 | 無效 |
| C3 | 完全不用參考音訊 | 6 | 0 | 2 | 25% | 5.9 | 5 | 0 | 有效但不可落地† |
| C4 | 片長 5.17→3.04 秒（73 幀） | 7 | 1 | 0 | 0% | 0.5 | 6 | 0 | **有效** |
| C5 | 音訊 flow shift 3.0→6.0 | 1 | 0 | 7 | 87% | 48.1 | 0 | 0 | 無效 |
| C6 | 官方風格 prompt（片長不變） | 7 | 0 | 1 | 12% | 6.6 | 6 | 0 | **有效** |
| C8 | CONTINUE 流程＋EP7 台詞 | 8 | 0 | 0 | 0% | 0.0 | — | — | 流程對照‡ |
| C9 | CONTINUE 流程＋EP1 原台詞 | 8 | 0 | 0 | 0% | 0.0 | — | — | 流程對照‡ |

※ C1 的 prompt 結尾我寫了 "Afterwards everything is silent."，8/8 都被念出來，而台詞本身全部乾淨——這是**測試設計造成的假 FAIL**，但也證明了「`<d>…</d>` 以外的敘述文字會被模型念出來」。故改做 C1m。
† C3 拿掉參考音訊會失去 Luca 的音色鎖定，且仍有 2/8 失敗；音色相似度我**沒有量測**。
‡ C8/C9 換了 workflow，不能與 C0 逐 seed 配對，只能說明「CONTINUE 流程本身乾淨」。C9 一開始因程式把預期台詞寫死而誤判（全 FAIL），已用正確台詞 "It was huge!" 重新計分，錯誤紀錄標記作廢（`results.jsonl.bak_before_rescore` 為重算前備份）。

**C7 holdout（8 個全新 seed）與回歸：**

| 組別 | 條件 | PASS | FAIL | 平均多出字 | FAIL→PASS | PASS→FAIL |
|---|---|---|---|---|---|---|
| holdout（EP7 clip1 用） | C0 基線 | 1 | 7 | 47.1 | — | — |
| holdout | **C7＝C4+C6** | **8** | 0 | 0.0 | 7 | 0 |
| EP6 clip1（4 seed） | C0 | 2 | 2 | 26.2 | — | — |
| EP6 clip1 | C7 | 4 | 0 | 0.0 | 2 | 0 |
| EP1 clip4「Really?/Yeah./Promise?」（CONTINUE，4 seed） | C0 | 4 | 0 | 0 | — | — |
| EP1 clip4 | C10（107 幀，輸出 3.54 秒） | 4 | 0 | 0 | — | — |

EP1 多句台詞的逐字稿在原樣與縮短後都是完整、順序正確的 "Really? Yeah. Promise?"（1 筆為 "Yeah!"）——**沒有截斷、沒有順序錯亂**。

## 三、根因排序（附實驗證據）

1. **台詞後的長空檔（START、5.17 秒、無音訊 context）— 主因，證據最強。** C4 只改片長就 87%→0%（7 PASS＋1 WARN）；C8/C9 在有 22 幀 context 的流程裡 16/16 乾淨；歷史 START 84 筆中 80 筆 FAIL。
2. **prompt 的組成方式 — 次要，但與 1 有交互作用。** C6 在片長不變下 87%→12%；但 C1m（極短、沒有收尾約束）100% FAIL，C1 證明「`<d>` 外的敘述會被念出來」。**C6 同時改了好幾處**（移除規劃散文、改時間軸格式、把收尾與「禁止多餘對白」集中在最後一段），我**沒有把這些子因素拆開**，所以只能說「結構化的收尾段有幫助」，不能指認是哪一句。
3. **參考音訊的存在 — 可能的放大因子，機制未證實。** C3（不用）25%，優於基線；但 C2 顯示「長度」不是原因。不建議依此改，因為會失去音色鎖定。
4. **已排除：** 參考音訊長度（C2）、音訊 flow shift（C5）、prompt 單純變短（C1m）、tokenizer 截斷（A3，無截斷）、Planner 台詞本身（A1，單句乾淨）、production contract（A2，不驗證這些參數）。
5. 「模型本身限制」無法排除：C4/C6/C7 能壓住它，但根本機制（為何空檔會被補話）無法由黑箱實驗證明。

## 四、落地路線（只是計畫，**未套用任何東西**）

**建議：路線 2（改 compiler 與片長注入）為主，路線 3（QC＋自動 reroll）當保險。路線 1（只調 workflow 參數／參考音訊）不夠。**

1. 路線 1（只改 workflow 參數／參考音訊、不觸發 SHADOW_ORIGIN）：**不可行或不足。** 只改片長會讓 prompt 的時間軸（寫死到 5.17 秒）與實際長度不一致；改參考音訊（C2）無效；C5 無效。且 manifest 的 `clip_duration` 目前是 `PARTIAL / overrideable=false`，根本沒有注入器。
2. **路線 2（H3-3 patch）：** (a) 為 `clip_duration` 做注入（節點 132，落在合法幀數 17k+5）；(b) `materialize_target_timeline` 依「最後一句結束 + 收尾時間」產生時間軸與片長（C7 的收尾約 1.2 秒）；(c) prompt 改成 C6 風格；(d) 檢查 `RUNTIME_BUDGET`、`dialogue_timing_budget`、episode runtime plan 與 assembly 是否假設每段 5.17 秒。
   - 新片段（`plan-next`/`auto-produce-next`/`generate-next`）會重新編譯，天然套用新 prompt。
   - **既有 frozen candidate 的 reroll 仍會帶舊 prompt**（舊的 5.17 秒版本）；若要讓它們也享有修法，需要先前提過的「recompile frozen prompt」流程。我在這次**沒有驗證** contract 對新 prompt＋新片長的 sha 比對會不會通過（`contract.py` 約 L980），H3-3 開工第一步要先在副本上測。
3. 路線 3（M14：ASR 硬 QC＋自動 reroll）：不改 H3 流程核心，風險最低，但成本高。

**reroll 次數與時間成本（單一 START 片段）：**
- 現況：基線通過率實測 2/16＝12.5%（歷史 EP7 為 0/78：77 筆 FAIL、1 筆無法判定）→ 平均約 8 次渲染，每次約 90 秒 ≈ **12 分鐘**／片段，另加 ASR（CPU，我沒有量時間）。
- 套用 C7：實測 12/12 通過（95% 信心下限約 78%）→ 平均 ≤1.3 次，每次約 57 秒 ≈ **1.2 分鐘**／片段。仍建議保留 QC＋reroll 當保險，因為樣本只有 12。

## 五、H3 對接點（給 H3-3 的檢查表）

| 對接點 | 位置 | 這次是否確認 |
|---|---|---|
| 片長控制項 | `resources/workflow_manifests/h3_*_voicelock.json`（`clip_duration` PARTIAL）；`workflows/manifest.py` | 已讀 manifest；`workflows/injector.py` 尚未讀 |
| 時間軸產生 | `planning/target_timeline.py::materialize_target_timeline` | 只看到函式清單，未逐行審 |
| prompt 組成 | `planning/h3_execution_prompt.py`（`_v2_speech_detailed_description`、`_dramatic_objective_line`、`_continuity_retention_line`…） | 同上 |
| 合約檢查 | `production/contract.py`：`PROMPT_RUNTIME_PARITY`、`RUNTIME_BUDGET`、SHADOW_ORIGIN（約 L980） | 檢查名稱與關鍵欄位已確認，新 prompt 是否通過**未測** |
| 台詞分割／預算 | `production/speech_contract.py::build_dialogue_split_plan`、`dialogue_timing_budget` | 未測 |
| 驗收 | `h3-dialogue-qc`（`--file --expected` 已可用） | 已使用 |

## 六、限制與未驗證事項（請一併考慮）

- 台詞只測了一句 "I finally saw it myself."、一組角色（Luca＋Alberto），全是 START 單一說話者；**多句／長台詞的 START 片段沒有測**，收尾時間應如何隨台詞長度調整，還需要實驗（C7 的收尾約 1.2 秒只在 1.6 秒台詞上驗證）。
- 專案裡沒有「雙說話者的 START 片段」，EP1 clip4 是 CONTINUE，所以回歸只驗證了「縮短片長不會截斷／亂序」，**沒有驗證 START 多說話者的修法**。
- ASR 只能驗證文字與順序，**無法判斷是哪個角色在說話**；說話者是否混淆沒有機器驗證（只能人工聽）。音色相似度也沒有量測。
- 樣本小（每條件 8 筆、回歸 4 筆）；C6 的有效子因素未拆開；C3 的機制只是假設。
- 所有渲染是直接送 ComfyUI（非經 H3），輸出在 `/mnt/c/ai_tools/comfyui/output/h3_2_exp/`（前綴 `h3_2_`）；參考音訊副本在 ComfyUI input 根目錄（`h3_2_ref_short.wav`，原檔未動）。
- A1 的 LLM 原始回應沒有取得（資料庫未存，重放請求也沒拿到可解析的 JSON）。
- 總渲染 112 次；實驗期間 ai-comfyui `memory.events` 的 oom 全程為 0、MemAvailable 最低 35 GiB、H3 health 前後皆 ok。

## 七、檔案

- `pipeline_map.md`、`result.json`（含每條件的影片路徑與 ASR 逐字稿）、`seeds.json`
- `evidence/results.jsonl`（逐筆紀錄）、`evidence/phase1.log`、`phase1b.log`、`phase2.log`、`phase3.log`
- `scripts/`：`h3_2_lab.py`（可續跑引擎）、`c7.py`、`summarize.py`、`rescore_c9.py`、`a1_planner.py`、`a6_stats.py`
