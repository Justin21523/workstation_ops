# M14-3 ai-inbox 驗收報告（文字、PDF、圖片；音訊／影片留到 M14-3b）

## 結論（先看這裡）

- ai-inbox 與 rag-query 已完成，**A1–A7 全部通過，沒有觸發任何停止條件**；`ai-inbox.timer`（每天 03:17）已啟用，下一次 2026-12-08 03:17。  
- 入庫 LanceDB `multimodal_chunks` 共 **868 筆**（project\_docs 846＋personal\_inbox 22），1024 維 float16、無重複 chunk\_id。  
- 檢索（M14-1 題庫、文字題子集 37 題）：**不重排 hit@5 0.892、重排 hit@5 0.946（門檻 ≥0.90 通過）**；M14-1 實測 0.94，一致。  
- 沒改 H3 程式、DB、`ai-comfyui.service`，沒碰 LoRA／RVC／p12 證據／原始參考音。

## 第 0 步：Downloads 備份為什麼消失（已查清，沒有程式在刪）

- 檢查了 `media-tmp-clean`、`config-backup`、所有 user／system timer、crontab、`/etc/cron.*`、`tmpfiles.d`、shell history：**沒有任何一條規則會碰 `~/Downloads`**（media-tmp-clean 只處理 `/tmp`、comfyui temp 等固定目標）。  
- 真正原因：journal 顯示 **2026-12-07 06:54:50（我備份後約 2 分鐘）Dolphin（桌面檔案管理員，pid 6239）一次移除 1079 個檔案**（`xdg-desktop-portal-kde` 記錄 "item that was just removed"），其中包含 `m14_2_20261207_065250_*` 與 M14-1 的備份；隨後 06:55:14 Dolphin 對 `m14_1_..._queries_gold.json` 回報 "Access denied"——這兩個檔是唯讀（`-r--r--r--`），所以只有它們倖存。這是在你的桌面 session 裡的手動清理動作，不是排程。  
- 因此**沒有規則需要停用**，也沒有需要 sudo 的項目。依指示沒有補建舊備份。  
- `~/Downloads` 現存的平鋪備份前綴：`m14_1_20261207_011351`（僅 2 檔）、`m14_2_final_20261207_131423`（112 檔）、`m40b2_20261122_103808`（2 檔）。CURRENT\_STATE 記載的 `h3_3b5_review_*`、`h3_3c1_*`、`h3_3c1b_*`、`h3_3c1_review_*`、`h3_3c1b_review_*` **全部不在**；M14-1 備份只剩 2 檔、M14-2 第一次備份（`..._065250_`）已不在。建議之後把備份順手放一份到 `/mnt/backup6tb`（Downloads 對手動清理沒有防護）。

## 小修：gpu-lease `llm_profile()`

- 改成解析 `ai-llm status` 的 `active profile: <name>`（5 秒快取，解析失敗回 `unknown`）；自動切換條件（profile \== `iq3s-max`）不變。備份 `gpu_lease.py.bak_m14_3_profile`。  
- 注意：SIGHUP 只重載設定、不重載程式碼，所以我改完是**重啟 gpu-lease**（當時沒有租約）；`gpu-lease status` 現在顯示 `iq3s`。

## 實作

- 程式 `/mnt/c/ai_tools/rag/ai-inbox/`：`ai_inbox.py`（orchestrator，純 CPU，結束前 `assert "torch" not in sys.modules`）、`inbox_worker.py`（GPU worker）、`query_worker.py`、`rag_query.py`、`common.py`、`chunker.py`、`ai-inbox.service/.timer`。共用 `/mnt/c/ai_tools/rag/venv`，只補裝 `pypdf`、`pdfplumber`、`pylance`（`compact_files()` 需要）。指令符號連結在 `~/.local/bin/ai-inbox`、`rag-query`。  
- state：`ai-inbox/state/state.sqlite`（files、chunks、checkpoints、move\_history、batches、duplicates、pdf\_blank\_pages、runs）。稽核 `agent_audit/ai_inbox_YYYYMMDD.jsonl`。  
- 禁區（寫死）：`/mnt/c/ai_models/**`、`/mnt/c/ai_tools/RVC`、`minimax-h3-comfyui/**`、`~/Downloads/**`，以及路徑元件含 lora／rvc／p12 的路徑；拒絕時寫稽核。  
- 切塊：md 依標題（程式碼區塊內的 `#` 不算），過長依段落切（≤2800 字），只有標題的段落併入下一段；PDF 用 pypdf、抽不到再用 pdfplumber，仍抽不到的頁面記到 `pdf_blank_pages`（不做 OCR）；圖片一張一筆（caption 為空）。  
- 嵌入：一律 `gpu-lease run --class BATCH`；每批 ≤64 段文字或 ≤20 張圖；每個檔案（或大檔的切片）處理完就寫 2048 維 float32 shard（`rag_store/raw2048/<unit_id>.npy`＋`.ids.json`）與 `checkpoints`，整批做完退出。orchestrator 讀 shard、截斷 1024 維、重新正規化、轉 float16 寫入 LanceDB（先刪後寫，所以可重入）。  
- LanceDB 欄位：chunk\_id、domain、truth\_scope、media\_type、file\_path、file\_sha256、title、page、chunk\_index、caption\_or\_text、batch\_id、created\_at、vector（`fixed_size_list<float16>[1024]`）。原生 FTS 建在 `caption_or_text`（ngram 2–3，`use_tantivy=False`）。**欄位是我依 M14 規格的理解自訂的**（你貼的任務裡沒有欄位清單），若 M14 規格有不同欄位名請告訴我。  
- rag-query：查詢嵌入、向量檢索、（選用）重排在**同一次 BATCH 租約**內完成。

## 驗收（原始資料在 evidence/）

| 項目 | 結果 |
| :---- | :---- |
| A1 dry-run | 兩來源共 86 個會入庫（inbox 8：圖 4、PDF 2、md 2；project\_docs 78），3 個重複內容不入庫；前後檔案系統指紋、state、LanceDB 完全相同（0 寫入）。 |
| A2 正式入庫 | 17 個 BATCH 租約、共 868 chunk（project\_docs 846、inbox 22；圖 4、PDF 3 段、md 15），搬移 8 檔；全程 567 秒（租約累計僅約 102 秒，其餘是每批租約前的 15 秒閒置視窗）；單一 worker 峰值 VRAM 5334 MiB，整卡峰值 6520 MiB（基準約 1.2 GiB）；0 失敗。 |
| A3 冪等 | 立刻再跑：new 0、jobs 0、0.11 秒，LanceDB 仍 868 列。 |
| A4 還原 | undo 8/8 檔回原位且 SHA256 與搬移紀錄一致、LanceDB 回到 846 列、shard 同步清除；重新 apply 後重新嵌入（2 個租約）回到 868。 |
| A5 禁區 | `scan --path` 指向 `/mnt/c/ai_models`、`~/Downloads`、`/mnt/c/ai_models/llm`、`minimax-h3-comfyui/docs`（各含 `--apply`）全部 rc=2、稽核有 refused 紀錄；檔案系統與 state 0 變動。 |
| A6 搶佔續跑 | 入庫中第 1 個檔案 checkpoint 後送 `img-gen qwen-turbo`：worker 被搶佔 rc=75（已入庫 33 筆），img-gen 成功（0 OOM）；冷卻後重跑從 checkpoint 續做（只做剩下的 81 筆，沒重做已完成的），最終 LanceDB 982 列＝982 個不重複 chunk\_id＝state 982，pending 0。測試用的 8 個樣本檔事後已 undo 並從 inbox 刪除，LanceDB 回到 868。 |
| A7 檢索 | 見下表。 |

### A7（題庫 M14-1 `queries_gold.json`；新庫 868 筆）

| 題組 | n | 不重排 hit@5 / MRR@10 | 重排 hit@5 / MRR@10 |
| :---- | :---- | :---- | :---- |
| **文字題子集（text＋zh\_to\_en，已入庫的 md 題；判定門檻依據）** | 37 | 0.892 / 0.811 | **0.946 / 0.892** |
| 文字題 28（text） | 27 | 0.963 / 0.906 | 1.000 / 0.944 |
| 中文問英文內容 10（zh\_to\_en） | 10 | 0.700 / 0.553 | 0.800 / 0.750 |
| 全 50 題 | 50 | 0.720 / 0.660 | 0.760 / 0.720 |

- 37 題＝38 題文字類扣掉 **T26**（金標準段落在新庫找不到對應 chunk：M14-1 之後該報告內容或切塊已不同，無法對應；已列出、不計入）。  
- 全 50 題裡 12 題圖片題：只有 4 題的金標準圖有以同一張圖（SHA256 相同）進了 inbox 樣本，這 4 題 hit@5 0.75；其餘 8 題的圖（H3 審看包圖片）不在兩個來源內，所以全 50 題的數字必然偏低，**不代表檢索變差**。  
- 重排漏掉的：E04、E09（zh\_to\_en）。不重排漏掉：T28、E04、E07、E09。  
- 題庫對應是「檔案路徑＋文字開頭 60 字」，不是 chunk id；金標準題目字串沒有原文出現在被索引的 md 裡（已查，沒有洩題）。  
- 一次重排評估（50 題×20 候選）耗時約 33 秒（含載入）。

## 排程與整合

- `ai-inbox.timer`：每天 03:17 → `ai-inbox.service`（`run-daily`：`scan --apply`，週日另做 `compact_files()`；等 GPU 最多 4 小時）。手動 `systemctl --user start ai-inbox.service` 測過成功（last\_run.json ok）；`compact_files()` 手動測過（86→1 fragments；需要 pylance，已裝）。  
- ws-watch 新增「ai-inbox 最近一次執行失敗」檢查（讀 `agent_work/ai_inbox/last_run.json`）；以 `evaluate()` 驗證會告警、正常時不告警（**沒有真的送出 Discord 通知**）。備份 `ws-watch.bak_m14_3`。  
- trusted skill：`agent_skills/trusted/ai-inbox/SKILL.md`、`rag-query/SKILL.md`。

## 限制與已知事項

- **每個 worker 批次都要等 5080「util \<10% 連續 15 秒」**（自己上一批剛結束也算），所以 17 批共 567 秒、實際算力只用約 102 秒。可改成同一個 worker 處理更多檔案（但規格是每批 ≤64 段／≤20 圖）。  
- 圖片 caption 為空，圖片只能靠向量檢索；原生 FTS 已建立但 rag-query 目前只用向量（＋重排），沒有用 FTS／混合檢索（M14-1 結論：圖片查詢不用 naive BM25+RRF）。  
- 來源檔被刪除時，ai-inbox 目前**不會**從索引移除（只處理新增與內容變更）。  
- inbox 內容與已入庫檔案相同的檔案只入一份、留在 inbox 原處（目前 `m14_3_sample_kitchen_plates_COPY.jpg` 就是這樣，是我放的重複測試檔，可刪）。  
- 測試樣本：我複製了 6 個非敏感檔（2 PDF、3 圖、1 md）進 inbox 並已入庫在 `library/`；原檔都沒刪。inbox 原有的 `20261201_194822_0_img_*.webp` 與 `md2pdf-test.md` 也被一併搬進 `library/`。  
- `undo` 只還原 inbox 搬移的檔案（及其索引），不移除同一批次建立的 project\_docs 索引。  
- `project_docs` 會索引到本里程碑自己的報告（含 M14-1／M14-2 報告），屬預期。  
- PDF 樣本只有 3 段文字；沒有掃描型 PDF 實測（無文字頁面只標記、未做 OCR，`pdf_blank_pages` 目前 0 筆）。

## H3 對接點

H3 程式與 DB 未改。H3 的報告（`workstation_ops/h3_*`）已在 project\_docs 裡可被 `rag-query` 查到；H3 渲染一進 ComfyUI 佇列，入庫與查詢的 GPU 工作都會被 gpu-lease 讓路（A6 已實測）。