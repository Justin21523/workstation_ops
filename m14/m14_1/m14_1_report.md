# M14-1 儲存格式與 Embedding 維度實測報告

## 結論（先看這裡）
- **建議：1024 維（MRL 截斷）、float16、LanceDB 平面掃描（flat）起步；查詢後用 Qwen3-VL-Reranker-2B 重排前 20 取前 5（reranker = ON）；不用 int8；不用「圖文混排的 RRF 混合」。**
- 理由（皆來自本次實測，n=50 題、342 筆文件，一題 = 2 個百分點，**維度之間的差異多半在雜訊內**）：
  1. 2048 / 1024 / 512 的向量檢索 hit@5 都是 0.90，MRR 0.854 / 0.845 / 0.837；256 維 hit@5 0.92 但 MRR 降到 0.809。所以 1024 比 2048 省一半空間且幾乎無損；512 也可行，256 排名品質開始下降。
  2. float16 與 float32 排名結果相同（hit/MRR 一致），空間減半。
  3. **int8（fixed_size_list<int8>）在 LanceDB 0.42.1 無法使用**：IVF_PQ / IVF_SQ 無法在其上建立 index，且 float32 查詢向量對 int8 欄位報 `Invalid input, Column vector has element type Int8 and the query vector is Float32`。本報告 int8 的 hit/MRR 是以 numpy 還原後自行計算（標示 numpy_dequant），僅供參考排名品質（與 float 幾乎相同），**實際不可用**。
  4. **Reranker 有效**：以混合結果前 20 重排後 hit@5 由向量單用 0.90 升到 0.94（受 recall@20=0.94 上限限制）；「中文問英文內容」類由 0.70 升到 0.90，MRR 0.62→0.90；文字類 MRR 0.946→0.982；圖片類 hit@5 維持 0.833。相對於單純 RRF 混合（0.78），重排後 +0.16。
  5. **BM25（LanceDB 原生 FTS）+ RRF 反而讓整體變差（0.90→0.78）**：BM25 只索引文字，圖片題 hit@5 從 0.833 掉到 0.333（RRF 把圖片擠出前 5）；文字題持平；中文查英文 hit@10 0.7→0.9 但 MRR 略降。若要混合，只能對「純文字查詢」啟用，圖片要走向量路徑。
- 100k 筆推估（見下表）：1024/fp16 flat 約 196.5 MB、查詢工作集同量級，單機完全可承受，不需 index；超過約百萬筆再評估 IVF_PQ。

## 重要限制（誠實揭露）
- 語料僅 312 文字 chunk + 30 圖片；題庫 50 題（28 文字、10 中文查英文、12 圖片），題庫於跑分前凍結：SHA256 `0e2f3dd506f5ac2f7cea374dd56b286e2e0432ba43efa318933a5d229823ce18`（唯讀）。差異 ≤ 0.04 不應視為有意義。
- 342 筆資料**對 IVF index 太小**（LanceDB 提示 342<512 筆不具意義）；IVF_PQ/SQ 的 hit/延遲只證明「可建、可查」，不代表 100k 的召回，需 M14 以真實量級重驗。延遲 p50 皆 <4 ms，是呼叫開銷，**未外推**。
- 這是調參集等同評估集（題庫由我依語料撰寫），沒有保留集；圖片 gold 有多張近似圖採 any-of。
- **Tantivy**：LanceDB 0.42.1 已移除 Tantivy 整合（`Tantivy-based FTS has been removed`），混合實驗改用 LanceDB 原生 FTS；另以 tantivy-py 0.27.0 獨立跑 BM25 對照（hit@5 0.66，原生 0.66，結果接近）。中文以 bigram 預切詞。
- 向量為 bfloat16 推論後的 2048 維 float32 原始向量，只產生一次；其他維度為截斷後重新 L2 正規化（MRL），沒有重跑模型。

## 環境
- lancedb **0.42.1**、pyarrow 26.0.1、tantivy 0.27.0、torch 2.14.1+cu130（與 ComfyUI 同版，RTX 5080 sm_120 GPU 運算驗證通過）、torchvision 0.29.1+cu130（補裝，sentence-transformers 影像處理必要）。
- 模型：Qwen/Qwen3-VL-Embedding-2B（revision 9f2f7e710d6d）、Qwen/Qwen3-VL-Reranker-2B（revision 4bd860ac4f15），皆 Apache-2.0，已 `ai-models ingest` 至 `/mnt/c/ai_models/llm/embedding/qwen3-vl-{embedding,reranker}-2b-1.0/bf16`。
- 主程式（bench.py）不 import torch；GPU 工作在子行程，依 PCI bus id 鎖定 RTX 5080，ComfyUI /queue 為空才啟動，結束即退出。

## GPU worker 紀錄（均無 OOM、VRAM 皆在 5 秒內回基線）
| worker | VRAM 基線 MiB | 峰值 MiB | 秒 | MemAvailable | 退出後 VRAM |
|---|---|---|---|---|---|
| docs_img | 1094 | 6085 | 7.0 | 35892 → 最低 34141 MiB | 1094 (5s內回到基線) |
| docs_text | 1094 | 6413 | 11.2 | 35975 → 最低 34455 MiB | 1094 (5s內回到基線) |
| queries | 1094 | 5593 | 4.2 | 35958 → 最低 34577 MiB | 1094 (5s內回到基線) |
| rerank | 1089 | 6078 | 41.0 | 35861 → 最低 33355 MiB | 1089 (5s內回到基線) |

## 儲存矩陣（lancedb_m14_1_test，342 筆；IVF 參數 partitions=2）
| dim | dtype | index | 可建index | 可查詢 | 磁碟KB | build s | p50 ms | p95 ms | hit@5 | hit@10 | MRR | +BM25 RRF hit@5 | +Rerank20→5 hit@5 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2048 | float32 | flat | - | 是 | 2740 | 0.0 | 0.975 | 1.296 | 0.9 | 0.9 | 0.854 | 0.78 | 0.94 |
| 2048 | float16 | flat | - | 是 | 1372 | 0.0 | 3.67 | 4.643 | 0.9 | 0.9 | 0.854 | 0.78 | 0.94 |
| 2048 | int8 | flat | - | 否(用numpy dequant評分) | 689 | 0.0 | None | None | 0.9 | 0.9 | 0.854 | 0.78 | 0.94 |
| 1024 | float32 | flat | - | 是 | 1372 | 0.0 | 0.603 | 0.794 | 0.9 | 0.9 | 0.845 | 0.78 | 0.94 |
| 1024 | float16 | flat | - | 是 | 688 | 0.0 | 1.923 | 2.183 | 0.9 | 0.9 | 0.845 | 0.78 | 0.94 |
| 1024 | int8 | flat | - | 否(用numpy dequant評分) | 347 | 0.0 | None | None | 0.9 | 0.9 | 0.845 | 0.78 | 0.94 |
| 512 | float32 | flat | - | 是 | 688 | 0.0 | 0.525 | 0.662 | 0.9 | 0.92 | 0.8372 | 0.78 | 0.94 |
| 512 | float16 | flat | - | 是 | 346 | 0.0 | 1.188 | 1.504 | 0.9 | 0.92 | 0.8372 | 0.78 | 0.94 |
| 512 | int8 | flat | - | 否(用numpy dequant評分) | 176 | 0.0 | None | None | 0.9 | 0.94 | 0.8359 | 0.78 | 0.94 |
| 256 | float32 | flat | - | 是 | 346 | 0.0 | 0.395 | 0.51 | 0.92 | 0.94 | 0.8087 | 0.76 | 0.94 |
| 256 | float16 | flat | - | 是 | 175 | 0.0 | 0.751 | 0.889 | 0.92 | 0.94 | 0.8087 | 0.76 | 0.94 |
| 256 | int8 | flat | - | 否(用numpy dequant評分) | 91 | 0.0 | None | None | 0.92 | 0.92 | 0.8067 | 0.76 | 0.94 |
| 2048 | float32 | ivf_pq | True | 是 | 4885 | 0.037 | 0.84 | 1.076 | 0.9 | 0.9 | 0.844 | 0.76 | 0.94 |
| 2048 | float16 | ivf_pq | True | 是 | 2489 | 0.042 | 3.22 | 3.752 | 0.9 | 0.9 | 0.844 | 0.76 | 0.94 |
| 2048 | int8 | ivf_pq | False | 否(用numpy dequant評分) | 689 | 0.0 | None | None | 0.9 | 0.9 | 0.854 | 0.78 | 0.94 |
| 1024 | float32 | ivf_pq | True | 是 | 2447 | 0.023 | 0.699 | 0.843 | 0.9 | 0.9 | 0.845 | 0.8 | 0.94 |
| 1024 | float16 | ivf_pq | True | 是 | 1249 | 0.024 | 1.762 | 2.089 | 0.9 | 0.9 | 0.8467 | 0.78 | 0.94 |
| 1024 | int8 | ivf_pq | False | 否(用numpy dequant評分) | 347 | 0.0 | None | None | 0.9 | 0.9 | 0.845 | 0.78 | 0.94 |
| 512 | float32 | ivf_pq | True | 是 | 1227 | 0.011 | 0.572 | 0.681 | 0.92 | 0.94 | 0.8419 | 0.8 | 0.94 |
| 512 | float16 | ivf_pq | True | 是 | 628 | 0.013 | 1.109 | 1.323 | 0.9 | 0.94 | 0.8375 | 0.8 | 0.94 |
| 512 | int8 | ivf_pq | False | 否(用numpy dequant評分) | 176 | 0.0 | None | None | 0.9 | 0.94 | 0.8359 | 0.78 | 0.94 |
| 256 | float32 | ivf_pq | True | 是 | 617 | 0.007 | 0.528 | 0.635 | 0.9 | 0.94 | 0.8035 | 0.78 | 0.94 |
| 256 | float16 | ivf_pq | True | 是 | 318 | 0.008 | 0.812 | 0.973 | 0.9 | 0.94 | 0.8452 | 0.8 | 0.94 |
| 256 | int8 | ivf_pq | False | 否(用numpy dequant評分) | 91 | 0.0 | None | None | 0.92 | 0.92 | 0.8067 | 0.76 | 0.94 |
| 512 | float32 | ivf_sq | True | 是 | 866 | 0.004 | 0.564 | 0.68 | 0.9 | 0.94 | 0.8392 | 0.78 | 0.94 |
| 512 | float16 | ivf_sq | True | 是 | 522 | 0.007 | 1.123 | 1.388 | 0.9 | 0.94 | 0.8392 | 0.78 | 0.94 |
| 512 | int8 | ivf_sq | False | 否(用numpy dequant評分) | 176 | 0.0 | None | None | 0.9 | 0.94 | 0.8359 | 0.78 | 0.94 |

## 100k 筆推估（解析式，非實測）
| dim | dtype | index | 100k 磁碟 MB | 查詢工作集 MB |
|---|---|---|---|---|
| 2048 | float32 | flat | 782.4 | 781.2 |
| 2048 | float16 | flat | 391.8 | 390.6 |
| 1024 | float32 | flat | 391.8 | 390.6 |
| 1024 | float16 | flat | 196.5 | 195.3 |
| 512 | float32 | flat | 196.5 | 195.3 |
| 512 | float16 | flat | 98.8 | 97.7 |
| 256 | float32 | flat | 98.8 | 97.7 |
| 256 | float16 | flat | 50.0 | 48.8 |
| 512 | float32 | ivf_pq | 203.8 | 6.6 |
| 512 | float16 | ivf_pq | 106.2 | 6.6 |
| 512 | float32 | ivf_sq | 246.0 | 48.8 |
| 512 | float16 | ivf_sq | 148.4 | 48.8 |
int8 僅列理論值，但 LanceDB 0.42.1 不可查詢。完整表見 raw/extrapolation_100k.json。

## 依賴與後續（給 M14）
- M14 向量欄位用 `fixed_size_list<float16>[1024]`；寫入時由 2048 維原始向量截斷＋重新正規化，原始 2048 維可另存冷備份以便日後改維度。
- 重排為每次查詢額外 GPU 載入模型（本次 1383 對約 41 秒含載入），常駐查詢需由 gpu-lease-scheduler 排程。
- **H3 對接點**：未動 H3 程式、DB、systemd；H3 報告 chunk 可直接進同一索引；之後 H3 Studio 的素材檢索可共用此格式。
