# H3-3c 結案報告（2026-12-07）
全域 `H3_STUDIO_PROMPT_COMPILER=v3` 已啟用；ws/patches 新增 `e833e95`（h3_3c0b_test_guard_fix），未 push。

## 1. 程式讀取點三題（步驟 1）
- (a) 預設 `off`：backend/src/h3_studio/core/config.py:41；`get_settings()` 有 lru_cache（config.py:275），需重啟才生效。
- (b) 不是建 episode 時快照；每次編譯讀該集 `episode_prompt_settings` row，無 row 才退回全域：planning/h3_prompt_v3/apply.py:55-57（db/models.py:1568-1574）。
- (c) 無 row 的 episode 其 reroll 會被重新編譯（apply.py:402-410 maybe_apply_v31；review_actions.py:1014、overrides.py:200、planning.py:2427/3246）。受影響為 16 集無 row 的舊 episode（其中 7 集未封存）；已為這 16 集補 `off` row（要改用 v3 就改該列）。**「reroll 不會 409」是由 off-row → maybe_apply_v31 回傳同一 request 物件推論，未實測**（H3 無不寫 DB 的 reroll 預檢 API）。
- 生產路徑 `ingest-script` 會自動替新 episode 寫入 v3 row（script_ingestion.py:301-307）。

## 2. 切換與相容（步驟 4-5、6b）
- apply 結果：evidence/apply_result_20261207_001954.json（env 備份 /etc/h3-studio/h3-studio.env.bak_h3_3c_closure_20261207_001954；DB 備份 /mnt/backup6tb/h3_3c_closure_predb_20261207_001954/project.db）。兩服務 /proc environ 與 get_settings 皆為 v3；health ok／j9k0l1m2n3o4。還原：sudo /mnt/c/ai_tools/agent/h3-3c-closure-apply.sh --undo 與 h3-3c-closure-undo.sh（補丁）。
- **步驟 3 漏記**：切換前未先記錄舊片 prompt SHA256（腳本一次完成）。改用切換前 DB 備份比對：EP1 抽樣 candidate 7c5d40cc final_prompt SHA256 前後相同（1312fc4a…）。
- 6b（/tmp 複本，0 渲染）：全域 v3 下無 row 新 episode → episode_compiler=v3、其 clip uses_v31=True；16 集 off row → off；E2E-3 凍結輸入重編譯 = r5-v3.4（124 幀、無 violations），SHA 與當時 candidate 相同。evidence/step6b_global_noshot.json。

## 3. 外洩調查與修補
- 交接文件的「Discord 外洩 0」**不成立**。2026-12-06 23:29 +08 h3-studio 重啟，delivery worker 補送 E2E-3 期間積壓通知。
- 查 external_message_id 後：**真正貼到公開頻道的是 139 則 QC_COMPLETE**（Episode 177，皆未標 test_run；入列時 flag 已過期／未涵蓋，送出端又沒查 episode 已封存）。已用 Hermes/H3 同一 bot token 逐則刪除：成功 139／已不存在 0／失敗 0（evidence/leaked_discord_139.json、leaked_discord_delete_result.json）。
- **send_discord 對測試回傳 None，dispatcher 仍記成 SENT（假 SENT）**：補送期間共 **279** 筆（QC_QUEUED 139、REVIEW_PENDING 139、ASSEMBLY_COMPLETE 1；無 message id，未實際送出；先前口頭估的 169 以 DB 查詢為準更正為 279）。已由 test_guard 從源頭改為 SKIPPED。
- 當日另有 1 則 OPERATIONAL_TEST（16:30:03Z，Justin 的操作測試），非 episode 事件，已納入新基準（有 message id 671；SENT 2346）。
- 補丁 6a：commit e833e95；pytest 6 項新測試（原始碼上 5 紅 1 綠，套用後全綠）；全套回歸失敗集合與原始碼相同。h3-apply-patch 只重啟 h3-studio，qc-worker 另以 SIGINT 重啟載入新入列邏輯。
- 補積壓腳本 h3-3c-closure-apply.sh 執行時積壓已為 0（送完後才執行），SKIPPED 0 筆；僅補 16 列 off row。

## 4. 6c 實拍抽測（走 ingest-script，per-episode v3 row）
- Episode 50b088e3（2 人、同場景 harbor_pier_dawn、2 支短台詞；settings_json.test_run=true；已封存）。
- 渲染 2／4（0 重抽、0 OOM）：Clip1 START／Clip2 SPEAKER_FIX(5/5)：CER 0.0／0.0，文字 PASS、聲紋 PASS、嘴型 human_review／PASS；組片 PASS、142 幀 5.9167s、av_diff 0.667 ms、>5ms 異常 0、同場接點 join-qc PASS（scene_sim 0.9922）。成片 previews/H3_3c_closure_preview.mp4。
- 等 5 分鐘後驗證：有 message id 筆數 671→671、SENT 2346→2346；該集 discord/telegram 通知全為 SKIPPED（error_message=test_guard），desktop 由既有邏輯 SKIPPED；無 PENDING/SENDING 殘留。旗標已清除（過期舊旗標備份：evidence/test_run.flag.bak_*）。

## 5. 子專案 A 待辦
1. **全套回歸原本就有 14 failed／62 errors（技術債第一項）**，清單：evidence/regression_preexisting_failures_14F_62E.txt。
2. H3 單支提速（Turbo LoRA／步數／快取）與降低 reroll 率 Deep Research（Justin 新增題目）。
3. E2E-3：3 支 FAIL_WRONG_MOUTH（#6、#14、#57）、28 支 mouth human_review、join-qc preview 74/90（82.2%）、重抽倍率 141/95=1.48×、文字殘餘 3 筆（#38 HEAD_DROP、#53 TAIL_DROP、#32 EXTRA_SPEECH）。
4. Qwen-Image-2.1（img-gen qwen-turbo）非商用元件授權。
5. 舊 `test_run.flag` 仍靠 TTL；建議 flag 不作為唯一防線（現已有 episode 封存回查）。

## 6. 備份
git bundle：/mnt/backup6tb/h3_ws_patches_20261207_004825.bundle（verify OK，含 e833e95）；步驟 8 Downloads 平鋪備份見下。
