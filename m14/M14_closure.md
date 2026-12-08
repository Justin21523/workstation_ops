# M14 結案文件（ai-inbox＋統一 RAG＋gpu-lease-scheduler）— 2026-12-07

M14 共 M14-1、M14-2、M14-3、M14-3b、M14-4、M14-5 六輪，全部實測驗收。各輪報告：`m14/m14_1` … `m14/m14_5/m14_5_report.md`（evidence、result.json 都在同目錄）。

## 1\. 各輪決策摘要

| 輪 | 決策與結果 |
| :---- | :---- |
| M14-1 | 儲存格式：**1024 維（MRL 截斷）、float16、LanceDB 平面掃描**；查詢後 Qwen3-VL-Reranker-2B 重排前 20 取前 5（reranker ON）；不用 int8、不用圖文混排 RRF。圖文文字題 hit@5 0.94。 |
| M14-2 | `gpu-lease`（systemd \--user daemon，標準庫＋NVML，不 import torch）：BATCH／HIGH 兩級租約；ComfyUI 佇列忙碌、未知 GPU 程序或明確 HIGH 一律搶佔（SIGTERM→8 s SIGKILL，VRAM 回基準 \<0.5 s，T2 三次生圖皆成功）；T4 第一次失敗（切換未完成就核發）→ 加 `llm_switching` 硬阻擋後第三次通過。 |
| M14-3 | `ai-inbox`（文字、PDF、圖片，共用 venv 的 CPU orchestrator＋GPU worker，每批 ≤64 段／≤20 圖，shard＋checkpoint 可續跑）＋`rag-query`；每日 03:17 timer；禁區寫死（models、LoRA、RVC、p12、H3 repo、Downloads）。 |
| M14-3b | 音訊／影片入庫（ASR＋說話者分離＋場景關鍵幀）、欄位對齊規格、單批一租約（567→57 s）；說話者正確率 B2 91.8%。 |
| M14-4 | `rag-mcp`（stdio MCP）＋熱機 `qworker`（INTERACTIVE 租約）；GPU 忙時 CPU fallback（3.7 GiB 常駐、不重排）；接進 Hermes（`mcp__rag__*`，Discord 自動放行）。 |
| M14-5 | ①Hermes 優先 RAG（`rag_first` hook 強制）②聲紋命名說話者 ③H3 經驗庫（`h3_experience`）④\*\*QC 硬關卡（共用 `execute_review_command`）\*\*⑤本結案文件。 |

## 2\. 維運指令速查

- 租約：`gpu-lease status`（含 `interactive_reasons`）、`gpu-lease run --class BATCH|INTERACTIVE -- <cmd>`、`gpu-lease enable`（搶佔後解除停發）、`systemctl --user restart gpu-lease`（改程式要重啟；SIGHUP 只重載設定）。  
- 入庫：`ai-inbox scan`（乾跑）／`scan --apply`／`status`／`run-daily`（timer 用，先重新產生 H3 經驗檔再掃描）／`h3-export`（只重新產生 `rag_store/h3_experience/*.md`）／`rekeyframe`／`compact`；`ai-inbox undo --batch <id>`。timer：`systemctl --user list-timers ai-inbox.timer`（每天 03:17）。  
- 查詢：`rag-query`（CLI）；Hermes 用 `mcp__rag__rag_search／rag_keyword／rag_get／rag_status`。改 rag-mcp 程式後：結束舊的 `rag_mcp.py` 行程（Hermes 自動重連）；改 discord-guard 或 AGENTS 後：`systemctl --user restart hermes-gateway.service`，再跑 `cd ~/.hermes/hermes-agent && PYTHONPATH=. venv/bin/python /mnt/c/ai_projects/workstation_ops/m13/m13_4/preflight.py`。  
- Hermes 優先 RAG hook：`~/.hermes/plugins/discord-guard/rag_first.py`（備份 `__init__.py.bak_m14_5`；要關閉＝在 `__init__.py` 註解掉 `register_hook("pre_tool_call", rag_first.hook)` 並重啟 gateway）。  
- 說話者命名還原：`/mnt/c/ai_projects/workstation_ops/m14/m14_5/scripts/speaker_apply.py --undo`（原值在 `evidence/speaker_id_backup.json`）；改完要 `build_fts`（`ai_inbox.py` 內）。  
- QC 關卡：補丁 `h3-apply-patch m14_5_qc_gate`（已套用，commit `46d97f1` 在 `ws/patches`，未 push）；還原 `/mnt/c/ai_tools/agent/h3-m14-5-undo.sh --apply`（先 `--rehearse`）。QC 目錄可用環境變數 `H3_QC_DIR` 覆寫。稽核：`operator_audits`（action `candidate.approve.qc_force`）與 `candidates.output_metadata_json.qc_gate`。  
- 稽核／日誌：`/mnt/c/ai_projects/agent_audit/{gpu_lease,ai_inbox,rag_mcp}_YYYYMMDD.jsonl`。

## 3\. 與原規格的差異

1. **向量 1024 維 float16**（Qwen3-VL-Embedding 2048 維 MRL 截斷後重新正規化），不是原生 2048 維；不使用 int8。  
2. **LanceDB 0.42.1 已移除 Tantivy**：全文檢索改用 LanceDB 原生 FTS（ngram 2–3，`use_tantivy=False`）；M14-1 以獨立 tantivy-py 0.27.0 做 BM25 對照（結果接近）。  
3. **gpu-lease 新增 INTERACTIVE 等級**（規格只有 BATCH／HIGH）：給 rag-mcp 查詢用，無閒置窗與冷卻、最多 1 個、可與 BATCH 並存（預估 9／8 GiB）、`wait_s` 逾時立即 denied。  
4. **說話者分離用 pyannote community-1**（pyannote 4.2.0 覆蓋 whisperx 宣告的 `<4`；VAD 改 silero，分離不經 whisperx）。  
5. **Omni Captioner 留給 RTX 3090**：圖片 caption 目前為空，圖片只能靠向量檢索。  
6. 欄位 schema 依規格自訂（含 `source_sha256`、`tags`、`timestamp_start/end`、`speaker_id`、`extractor_version`）；M14-5 新增 domain `h3_experience`。

## 4\. 已知限制（誠實清單）

- **說話者命名門檻沒有保留集驗證**：margin 0.181 是 roster 校準值，但命名用的最短秒數門檻 0.5 s 是看過同一批 E2E-3／closure 資料後選的（無 holdout）。E2E-3 命名 87／97 段全對（精準率 100%、覆蓋 89.7%），嚴格準確率 89.7% **低於** B2 的 91.8%；邊界句（"Look\!"、"I am starving."）維持 SPEAKER\_00。  
- **dry-run 用推定方式判斷**：H3 DB 沒有明確 dry\_run 欄位，h3\_experience 以「沒有影片或帶 qualification\_bootstrap\_fixture」推定為 dry-run／fixture（歸 observed＋test\_asset）。  
- Hermes 優先 RAG 是「session 內第一次」門檻，不是每題；C3 最終 RAG 使用 10/10、來源正確 9/10（Q4 與報告數字不符）；模型偶爾仍會自己重算或寫壞批次 JSON（已用擋下訊息範例緩解）。  
- h3\_experience 的重抽查詢：E2E-3 因 FAIL\_WRONG\_MOUTH 被重抽的 clip 共 15 個（含 \#6、\#14、\#57），其他測試集也有同類紀錄；canonical 目前只有 EP1 的 24 個 candidate。  
- QC 關卡只讀 `agent_work/h3_qc` 的 JSON：FAIL 判定＝任一 verdict 以 `FAIL` 開頭（`human_review` 不算）；沒有 QC 紀錄只標 `qc_missing` 不擋；不可讀／無 verdict 的 JSON 不當 PASS（標 `qc_unreadable`）。force 只收 API／LEGACY\_API／DESKTOP 來源。  
- `h3-apply-patch` 內建的「測試通知」會真的對 discord 送出（status SENT、有 message id）：本輪套用時多出 1 筆（message id 計數 671→672，發生在實拍基準之前），**那則 Discord 訊息尚未刪除**（需要 Justin 決定，沿用 `h3_3c_closure/scripts/delete_leaked_discord.py` 的方式）。  
- 每個 ai-inbox worker 批次要等 5080 util \<10% 連續 15 秒；E2E-3 長場景以每 \~10 秒一張關鍵幀處理，更細的視覺檢索需另做。  
- 全套回歸有既有 14 failed／62 errors（含 1 個收集錯誤 `test_p12_9_director_plan_maps_to_prefetch_draft.py`），與本輪補丁無關，集合前後相同。

## 5\. M14-5 第 4 步實拍摘要（QC 硬關卡）

測試 episode `9fe29745-dd01-404f-ab93-67bbd90451b9`（2 個 clip、2 次渲染；`settings_json.test_run=true`＋`h3_test_flag` 都在建立後立刻設定；已封存、旗標已 `clear()`）。Discord 有 message id 的筆數全程 672，未增加；該 episode 的通知投遞：discord／telegram 全部 `SKIPPED(test_guard)`、desktop SKIPPED。

1. clip 1 候選：真實 QC＝PASS；再以刻意錯誤的 `h3-dialogue-qc --file … --expected "The submarine launched yesterday at midnight."` 取得 `FAIL_HEAD_DROP`（CER 0.841），寫入該 candidate 的 h3\_qc 槽位（這筆 FAIL 是實際工具輸出，由驗收腳本存檔，真實 QC 另存 `evidence/live/clip1_real_qc.json`）。  
2. 照順序：API `/approve` → **409 QC\_GATE\_BLOCKED** → 直接呼叫 `execute_review_command(source="discord")`（含帶 force、以及 AUTOPILOT）→ **全部被擋**，訊息「QC 未通過：…，請重抽或到網頁 force 核准」→ force 空字串／純空白 → **400** → API force＋理由 → **放行**，candidate APPROVED，`qc_gate.forced=true`，`operator_audits` 1 筆。  
3. clip 2 候選：真實 QC＝PASS（CER 0.0）→ 核准成功，`qc_gate.state=PASS`、無稽核列。 證據：`m14/m14_5/evidence/live/`。

## 6\. 下一步

M15 自造工具工廠 → 4-C Elio 語音 → 4-E 三卡 → Graphiti；M16 創作模型盲評穿插。H3 Production Studio 深度升級專案在底座完成後另開（先做 Deep Research）。