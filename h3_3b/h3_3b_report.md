# H3-3b 報告：compiler r5-v3.1 接進 H3（2026-12-04）

## 一句話結論

**接線完成、開關預設 off；但還不建議在 H3-3c 全面啟用。** 台詞文字、CONTINUE 鏈、舊 clip reroll 都過了；**雙人聲紋（D3）和空景無人（D5）沒有過**。

## 門檻結果

渲染 57 次（上限 70），全部走 H3 正式 API。

| 項目 | 門檻 | 結果 | 判定 |
|---|---|---|---|
| D1 單句 START（EP7） | 文字 ≥7/8、第一格看得到港口 ≥6/8 | 8/8、8/8（港口為我肉眼判讀） | 過 |
| D2 2×2 | 找出聲紋對調主因 | 主因是參考音（見下節） | 過（有混淆因素） |
| D3 雙人 cut | 文字 ≥7/8、聲紋 ≥7/8 | 文字 8/8；聲紋兩句都對 **4/8**（單句 11/16） | **未過** |
| D4 START→CONTINUE→CONTINUE | 全過 | 文字 3/3、聲紋 3/3、片長正確、接縫連續 | 過 |
| D5 空景 4 支 | 無語音 4/4、主角或近景人物 0 | 無語音 4/4；主角 0；**1 支出現 3 個近景成年人**，另 3 支有遠景小人影 | **未過** |
| D6 相容性 | 舊 reroll、重編後 reroll 都成功 | 兩支都渲染成功 | 過 |
| 開關 off 零差異 | 測試失敗集合相同 | 相同（3 failed、61 errors）；passed 2263→2277 | 過（見「偏差」第 1 點） |

D6 的舊版 reroll 沿用舊 prompt，文字仍是亂講話（和以前一樣）；重新編譯後的 reroll 文字 PASS。

## D2：雙人音色的根因

同一組 8 個 seed、Alberto 先開口、連續鏡頭。每格 16 句。

| 編號方式 | 參考音 | 聲紋正確句數 | 兩句都對的片 | Alberto 句正確 | Luca 句正確 |
|---|---|---|---|---|---|
| 固定角色順序 | 原始 15 秒 | 3/16 | 0/8 | 0/8 | 3/8 |
| 固定角色順序 | 衍生短版 | 11/16 | 3/8 | 3/8 | 8/8 |
| 依開口順序 | 原始 15 秒 | 6/16 | 0/8 | 0/8 | 6/8 |
| 依開口順序 | 衍生短版 | 11/16 | 5/8 | 5/8 | 6/8 |

- **參考音是主因**：換成衍生短版，正確句數平均多約 6.5 句（約 +41 個百分點）。
- **編號順序影響小**：平均約 +1.5 句（約 +9 個百分點），樣本小，不能當定論。
- **限制**：原始與衍生版不只長度不同，內容語氣也不同，所以只能說「原始長參考音 vs 衍生短參考音」，不能斷定純粹是長度。原始兩段合計約 30 秒，超過官方 15 秒上限。
- 最常見的錯法是 **Alberto 的台詞聽起來像 Luca**。最好的設定下 Alberto 仍只有 5/8（D3 是 4/8）。
- 嘴型大多是對的人：64 句中 46 句對、1 句錯臉、5 句分不出、12 句量不到。問題在聲音，不在嘴型。
- 接線已核對：正式送出的 workflow 中，slot 0／1 與 prompt 的 `<Audio 1>`／`<Audio 2>` 一致。
- cut 沒有改善聲紋（D3 11/16，和同設定的連續鏡頭相同）。
- 聲紋比對基準是原始參考音（ECAPA，CPU）；差距 ≥0.1 才算判定。本次沒有落在「無法判定」的句子。Alberto 原始參考音前後半自身相似度只有 0.618（Luca 0.761）。

## 畫面觀察

- D3 換鏡後比較像「推近 Luca」，另一人仍在畫面裡，不是乾淨的單人鏡頭。
- D1 沒有指定 blocking，左右站位每支不同（這是預期行為，程式沒有寫死左右）。
- 縮圖在 `sheets/`。

## 做了什麼

- **A 資料**：新增四張表（`prompt_characters`、`prompt_scenes`、`episode_prompt_settings`、`clip_prompt_revisions`），不動既有資料。ClipSpec 新增選填的 `scene_id`、`blocking`、`shot_plan`，沒填時不會出現在序列化結果。
- **B 編譯器**：`planning/h3_prompt_v3/`。14 個單元測試，含指定的 (a)–(f)。
- **C 接線**：版本感知的合約與 SHADOW 重編比對、重新編譯 API、節點 #132 片長、扁平鍵名檢查、episode 開關。
- **衍生參考音**（原檔未動，SHA256 前後一致）：
  - Alberto：原檔 4.80 秒起 5.15 秒，一整句 "Wait, if I can do that, then I can definitely build the Vespa!"
  - Luca：原檔 1.95 秒起 5.60 秒。**他沒有任何單句達 5 秒，所以用了三個連續的完整句子**，和任務要求「一句」不同。

## 偏差與我中途修正的事（請看）

1. **我先前的「失敗集合相同」漏了 migration 測試**：套用前的比對讀不到新 migration。套用後多出 3 個失敗，原因是兩個測試檔寫死舊的 head 版本。已用 `h3_3b_tests` 改成指名版本，再對正式樹重跑，失敗集合與基準相同。
2. **C4 manifest**：節點 #132 已可由編譯器覆寫，但 UI 控制項的 `overrideable` **沒有**改成 true。改了的話，開關 off 時使用者會看到一個存得下去、卻不生效的片長欄位。
3. **C4 範圍**：`RUNTIME_BUDGET` 與注入用實際幀數；assembly 與核准本來就量實際媒體長度。**規劃階段的 episode runtime plan 估算沒有改**。assembly 這次沒有實測。
4. **新增兩個只在開關開啟時生效的行為**（原本手動規劃的 clip 無法走正式流程）：PLANNED → PROMPT_READY；接在最後一支 canonical 後的 clip 自動補 `previous_canonical_clip_id`（`h3_3b_link`）。
5. **舊的對白時間預算**：v3 開啟時降為不阻擋，由編譯器決定片長或回報 `split_required`。
6. injector 允許零參考，只限 v3 空景。

## 已知限制（未做或未驗）

- 只驗證了 `/prepare-candidate` 與 reroll。LLM 自動規劃、override、speaker fix 路徑有接上，但沒有實跑。
- 編譯器沒有讀既有的 `spatial_blocking`、表演指示、刻意非語言聲音（`intentional_vocal_events`）、打斷。**有非語言聲音的 clip 開 v3 會遺失它，且目前不會擋。**
- 只支援圖片與語音參考；有影片參考會報錯。
- 重新編譯沒有「取消」API。EP7 測試 clip `d5bef6c2` 現在有 revision 1，之後它的 reroll 都走 v3.1。
- D4 前兩支是 APPROVED，H3 不允許改成 REJECTED；它們留在已封存的測試 episode。
- 測試渲染有掛測試旗標。`h3-apply-patch` 套用三次，各會發一則它內建的測試通知到 Discord。

## H3 對接點

- 開關：`PUT /api/v1/episodes/{id}/prompt-compiler`（全域預設 `prompt_compiler=off`）。
- 登錄：`PUT /api/v1/projects/{id}/prompt-registry/characters/{speaker_key}`、`.../scenes/{scene_id}`。
- 重新編譯：`POST /api/v1/clips/{id}/recompile-prompt`。
- 注入：prompt、#132（秒＝幀/24）、`ref_images.ref_image_N`、`ref_audios.ref_audio_N`。
- 合約：`prompt_profile="r5-v3.1"` 由伺服器用凍結的 `v31_inputs` 重編比對；舊版維持原規則。
- Patch：`h3_3b_v31`、`h3_3b_link`、`h3_3b_tests`（完整 diff：`h3_3b_*.diff`）。未 commit。
- DB：alembic `f5g6h7i8j9k0` → `g6h7i8j9k0l1`；升級前備份位置見 `evidence/db_backup_dir.txt`。升降版已在副本驗證。
- 還原：`/mnt/c/ai_tools/agent/h3-3b-undo.sh`（先降 DB，再依序還原三個 patch；**四張新表的登錄資料會一併刪除**）。這支腳本本身沒有實跑過。

## 待 Justin 填寫：場景欄位

目前 `harbor`（cast_only）與 `harbor_empty`（empty）只填了 H3 資料裡出現過的字句：

| 欄位 | 現值 | 出處 |
|---|---|---|
| location | a small coastal harbor with stone walkways and distant water | EP11 continuity |
| lighting | Soft golden evening light over a small harbor | EP11 style |
| ambience | Gentle harbor water laps against the stone quay. A light sea breeze rustles clothing and hair. | EP5–7 audio |
| **time_of_day** | （空） | 請填 |
| **landmarks** | （空） | 請填 |
| **default_blocking** | （空） | 請決定要不要有預設左右 |
| **場景參考圖** | （無、未啟用） | 請決定 |

## 待 Justin 確認：角色外觀（draft）

- Luca：a boy with curly dark-brown hair, large brown eyes and a pale blue plaid button-up shirt
  - 台詞前的身份標記：the boy with curly dark-brown hair in the pale blue plaid shirt
- Alberto：a boy with curly light-brown hair under a brown cap, green eyes, tanned skin and a yellow tank top
  - 台詞前的身份標記：the boy in the brown cap and yellow tank top

## 建議的下一步（需要你決定）

1. **Alberto 的參考音**：換幾段語氣平穩的衍生版做比較（現在這段是興奮喊叫；它是否影響聲紋，尚未驗證）。
2. **空景**：決定遠景人影能不能接受；若要完全無人，可以試場景參考圖。
3. 聽 D3 全部 8 支，確認聲紋判定和耳朵一致。
