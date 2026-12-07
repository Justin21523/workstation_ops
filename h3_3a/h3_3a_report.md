# H3-3a 報告：官方原檔核對與 compiler_v3 原型（2026-12-04）

沒有改 H3 程式碼與資料庫（candidates 前後 137 筆）。測試旗標已清除，ComfyUI 佇列清空。

## 一句話結論

**台詞問題在這批測試中全部解決；畫面還沒過關。** 77 次渲染的文字判定全部 PASS，但「空景不出現人」和「畫面沒有系統性退化」兩項門檻沒有完全通過。

## 做了什麼

1. 官方原檔：`minimax-h3-comfyui/docs/official/`（未 commit），全部抓到；逐條核對在 `claims_check.md`。
2. 編譯器：`h3_3a/compiler_v3/`（純函式）；32 個真實 ClipSpec 的單元測試 11 項通過；輸出在 `prompts_v3/`。
3. 語意覆蓋對照表：`h3_semantic_coverage_map.md`。
4. 渲染 77 次（上限 80），直接送 ComfyUI。每組前檢查：OOM 0、H3 health ok、可用記憶體 ≥34 GiB。

## 中途修正（重要）

第一輪 57 支後發現：EP5／6／7 的地點只寫在 `continuity` 的「Establishing two-shot, harbor setting.」，整句被當成規劃散文丟掉，prompt 裡完全沒有地點。我改成保留地點（"The setting is a harbor."，版本 `v3-proto-2`），再渲染第二輪 20 支。第一輪結果與 prompt 保留在 `evidence/prompts_v3_round1/`。
第二輪是看到第一輪結果後才改的，所以畫面部分屬於**調整後重驗**，不是獨立的 holdout。

## 門檻結果

| 項目 | 門檻 | 第一輪 (proto-1) | 第二輪 (proto-2) | 判定 |
|---|---|---|---|---|
| V1 EP7，v3 片長 3.04 s | ≥15/16 | 16/16 | 8/8（只重跑 hold8） | 過 |
| V1 固定 5.17 s | ≥6/8 | 8/8 | 未重跑 | 過 |
| V2 EP5＋EP6 | ≥7/8 | 8/8 | EP6 4/4（EP5 未重跑） | 過 |
| V3 雙說話者文字 | ≥7/8 | 8/8 | 8/8 | 過 |
| V4 空景無語音 | 8/8 | 8/8 | 未重跑 | 過 |
| V4 出現人物 | ≤1/8 | 偵測器 4/8 | 未重跑 | **未過** |
| V5 CONTINUE | 4/4 | 4/4 | 未重跑 | 過（文字） |
| V6 有人物的無台詞片 | 4/4 | 4/4 | 未重跑 | 過 |
| 畫面無系統性退化 | — | 退化 | 整體改善，EP7 仍較差 | **未完全通過** |

對照（H3 現行 prompt，H3-2／2b 的紀錄）：EP7 s8 1/8、hold8 1/8，EP6 2/4，雙說話者 2/8。

## 畫面

**背景是否看得到港口／水面**（我用肉眼看每支第一格，`sheets/background_grid_C0_R1_R2.jpg`）：

| | 現行 (C0) | v3 第一輪 | v3 第二輪 |
|---|---|---|---|
| EP7 | 8/8 | 3/8 | 5/8 |
| EP6 | 1/4 | 1/4 | 2/4 |
| 雙說話者 | 0/8 | 2/8 | 4/8 |
| 合計 | 9/20 | 6/20 | 11/20 |

- 看不到港口的那些，多半是暗色門窗牆面。現行 prompt 也常出現（EP6、雙說話者），不是 v3 才有；成因我沒有驗證。
- 只寫「港口」一個詞，只能部分壓住。要穩定需要場景描述（地點、時段、光線），而這些 ClipSpec 沒有寫。
- 左右站位：v3 固定 Luca 左、Alberto 右，視覺判讀全部一致；現行 prompt 會左右互換。
- 暖色黃昏光（本機模型判讀，僅供參考）：兩邊都不穩定。對白片的 spec 沒有寫時段。
- 視覺判讀回報多餘人物：0 支。
- 並排圖：`sheets/compare_*`（第一輪）、`sheets/compare_R2_*`（第二輪）。

**V4 空景人物**：偵測器在 4/8 支框到「人」，框高只有畫面 2～3%。放大看（`sheets/V4_person_detections_zoom.jpg`）：s7 是防波堤上兩個清楚的遠景人影；s1、s6、s8 只有幾個像素，無法確定。同一偵測器量現行 prompt 的無台詞空景是 5/8。照偵測器數字記為未通過。

## 雙參考音是否真的都吃進去

- `nodes_minimax_h3.py` 的鍵名是 `ref_audios.ref_audio_0`、`ref_audios.ref_audio_1`，逐一編碼。
- 對照實驗：同 prompt、同 seed，拔掉第二個參考音，解碼後的音訊與畫面 md5 都不同（`evidence/v3_second_audio_proof.json`）。這證明第二個輸入有作用；沒有在 ComfyUI 內部另外記錄編碼次數。

## 嘴型歸屬（探索性，不能當門檻）

V3 兩輪共 16 支（MediaPipe，多數幀抓得到兩張臉）：

| 說話者 | 對的臉在動 | 分不出 | 另一張臉在動 | 無法判定 |
|---|---|---|---|---|
| Alberto（右，32 句） | 26 | 2 | 3 | 1 |
| Luca（左，中間的 "Yeah."，16 句） | 2 | 9 | 3 | 2 |

右邊的臉整體動得比較多，可能有偏差；"Yeah." 太短。結論是**量不準，需要人眼確認**。H3-2 hold8 C0 #4 抓不到足夠的臉，無法判定。

## 已知限制

1. 官方規定參考音合計 ≤15 秒、每段 2–15 秒；Luca、Alberto 原檔各 15.04 秒，雙參考約 30 秒。原檔未動。
2. S 編號依固定角色順序（任務要求），官方寫法是依開口順序（claims_check #28）。
3. 只有 Alberto 說話時，仍需一併掛上 Luca 的參考音，編號才對得上。
4. detailed_description 約 100～330 詞，官方建議 350–500。
5. v3 還沒做：讀 `spatial_blocking`、表演指示、打斷（cutoff）、刻意的非語言聲音、切鏡。
6. EP1 clip1、EP2、EP3 的 START 沒有任何地點資訊。
7. 自由文字清理靠規則（否定詞、說話動詞、規劃詞），可能誤刪；每筆刪改都記在 `prompts_v3/*.record.json`。
8. V3 用的是原本屬於 CONTINUE 的 EP1 clip4 內容，以 START 方式渲染（同 H3-2b S3）。
9. 短句（<1 秒）的聲紋無法可靠驗證，這次沒有做聲紋比對。

## 需要 Justin 決定（美術項目，我沒有代決定）

1. 場景與光線描述要放哪裡：(a) episode 層固定一段（建議，跨段一致）、(b) 每個 ClipSpec 自帶、(c) 加場景參考圖。
2. 角色外觀文字（`compiler_v3/roster.py`）是我照參考圖寫的，請確認。
3. 預設站位 Luca 左、Alberto 右是否可以。
4. 空景裡的遠景小人影能不能接受。

## H3 對接點

- 輸入：ClipSpec、`reference_speakers` 角色順序、參考資產綁定（detail API／DB）。
- 輸出：`prompt` → `PrimitiveStringMultiline`（#138）；`clip_duration_value` → `PrimitiveFloat`（#132）；`ref_images`／`ref_audios` 順序 → `MiniMaxH3ReferenceToVideo`（#136）的扁平鍵名（H3 現行已是這種寫法）。
- 會受影響：`planning/h3_execution_prompt.py`、`h3_prompt_semantic_coverage.py`、`production/contract.py`、`workflows/injector.py`、candidate 的 `compiler_version`。

## H3-3b 整合計畫

建議：**可以開工做合約與接線，但先不要設為預設**，等畫面項目有決定並重驗。

1. 場景資料：依上面第 1 題的決定，讓編譯器拿得到地點與光線。
2. 合約改在 ClipSpec 層驗證：逐字比對換成「權威欄位存在＋編譯紀錄＋結構檢查」（照對照表）。
3. SHADOW 改用 v3 重新編譯比對。
4. 片長：`clip_duration` 注入節點 #132；CONTINUE 要加 22 幀；超過 141 幀走 `split_required`。
5. 凍結 prompt：提供重新編譯流程，舊 prompt 不就地覆寫。
6. `compiler_version` 升版；舊 candidate 保留舊 prompt，不回頭改。
7. 以新的 seed 做 holdout（EP7、EP6、雙說話者、空景），畫面與文字一起看。

改 H3 程式需要 Justin 核准，並透過 `h3-apply-patch`。

## 人工確認清單

- V3 影片：聽聲音是否分得出兩人、看嘴型是否對人。
- 兩輪並排圖：背景與站位能否接受。
