import json, glob, os
B="/mnt/c/ai_projects/workstation_ops/m14/m14_1"; R=json.load(open(B+"/raw/stage3_results.json")); N=100_000
bw={"float32":4,"float16":2,"int8":1}
ext=[]
for c in R["configs"]:
    d,dt,ix=c["dim"],c["dtype"],c["index"]; vec=d*bw[dt]+(4 if dt=="int8" else 0)
    disk=N*(vec+ (12 if dt=="int8" else 12))  # + id (~12 B incl. string) approx
    idx_extra=0
    if ix=="ivf_pq": idx_extra=N*(d//8+8)+256*d*4   # PQ codes (d/8 subvec, 8 bit) + rowid + codebook(fp32)
    if ix=="ivf_sq": idx_extra=N*(d+8)
    ram_flat=N*vec; ram_idx=(N*(d//8)+256*d*4) if ix=="ivf_pq" else (N*d if ix=="ivf_sq" else ram_flat)
    ext.append({"dim":d,"dtype":dt,"index":ix,"disk_mb_100k":round((disk+idx_extra)/2**20,1),"query_ram_mb_100k":round((ram_idx if ix!="flat" else ram_flat)/2**20,1),
      "queryable_in_lancedb_0.42.1":c["query_ok"],"index_buildable":c["index_build_ok"],"measured_disk_bytes_342rows":c["disk_bytes"]})
json.dump({"method":"analytic from measured bytes/row (vector bytes + ~12 B id + IVF_PQ codes d/8 B+8 B rowid+fp32 codebook 256*d*4; IVF_SQ d B+8 B); latency NOT extrapolated: 342-row timings are call overhead",
  "N":N,"rows":ext},open(B+"/raw/extrapolation_100k.json","w"),indent=1)
w=[json.load(open(f)) for f in sorted(glob.glob(B+"/raw/worker_*.json"))]
L=[]
L.append("| dim | dtype | index | 可建index | 可查詢 | 磁碟KB | build s | p50 ms | p95 ms | hit@5 | hit@10 | MRR | +BM25 RRF hit@5 | +Rerank20→5 hit@5 |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for c in R["configs"]:
    v=c["vector_only"]; L.append(f'| {c["dim"]} | {c["dtype"]} | {c["index"]} | {c["index_build_ok"] if c["index"]!="flat" else "-"} | {"是" if c["query_ok"] else "否(用numpy dequant評分)"} | {c["disk_bytes"]//1024} | {c["index_build_s"]} | {c["latency_ms_p50"]} | {c["latency_ms_p95"]} | {v["hit@5"]} | {v["hit@10"]} | {v["mrr"]} | {c["hybrid_rrf"]["hit@5"]} | {c["hybrid_rerank20"]["hit@5"]} |')
tbl="\n".join(L)
X=["| dim | dtype | index | 100k 磁碟 MB | 查詢工作集 MB |\n|---|---|---|---|---|"]
for e in ext:
    if e["dtype"]!="int8" and (e["index"]=="flat" or e["dim"]==512): X.append(f'| {e["dim"]} | {e["dtype"]} | {e["index"]} | {e["disk_mb_100k"]} | {e["query_ram_mb_100k"]} |')
W="\n".join(f'| {x["name"]} | {x["vram_baseline_mib"]} | {x["vram_peak_mib"]} | {x["elapsed_s"]} | {x["memavail_before_kib"]//1024} → 最低 {x["memavail_min_kib"]//1024} MiB | {x["vram_after_5s_mib"]} (5s內{"回到" if x["vram_after_5s_ok"] else "未回到"}基線) |' for x in w)
rep=f"""# M14-1 儲存格式與 Embedding 維度實測報告

## 結論（先看這裡）
- **建議：1024 維（MRL 截斷）、float16、LanceDB 平面掃描（flat）起步；查詢後用 Qwen3-VL-Reranker-2B 重排前 20 取前 5（reranker = ON）；不用 int8；不用「圖文混排的 RRF 混合」。**
- 理由（皆來自本次實測，n=50 題、342 筆文件，一題 = 2 個百分點，**維度之間的差異多半在雜訊內**）：
  1. 2048 / 1024 / 512 的向量檢索 hit@5 都是 0.90，MRR 0.854 / 0.845 / 0.837；256 維 hit@5 0.92 但 MRR 降到 0.809。所以 1024 比 2048 省一半空間且幾乎無損；512 也可行，256 排名品質開始下降。
  2. float16 與 float32 排名結果相同（hit/MRR 一致），空間減半。
  3. **int8（fixed_size_list<int8>）在 LanceDB {R["lancedb"]} 無法使用**：IVF_PQ / IVF_SQ 無法在其上建立 index，且 float32 查詢向量對 int8 欄位報 `Invalid input, Column vector has element type Int8 and the query vector is Float32`。本報告 int8 的 hit/MRR 是以 numpy 還原後自行計算（標示 numpy_dequant），僅供參考排名品質（與 float 幾乎相同），**實際不可用**。
  4. **Reranker 有效**：以混合結果前 20 重排後 hit@5 由向量單用 0.90 升到 0.94（受 recall@20=0.94 上限限制）；「中文問英文內容」類由 0.70 升到 0.90，MRR 0.62→0.90；文字類 MRR 0.946→0.982；圖片類 hit@5 維持 0.833。相對於單純 RRF 混合（0.78），重排後 +0.16。
  5. **BM25（LanceDB 原生 FTS）+ RRF 反而讓整體變差（0.90→0.78）**：BM25 只索引文字，圖片題 hit@5 從 0.833 掉到 0.333（RRF 把圖片擠出前 5）；文字題持平；中文查英文 hit@10 0.7→0.9 但 MRR 略降。若要混合，只能對「純文字查詢」啟用，圖片要走向量路徑。
- 100k 筆推估（見下表）：1024/fp16 flat 約 {next(e["disk_mb_100k"] for e in ext if e["dim"]==1024 and e["dtype"]=="float16" and e["index"]=="flat")} MB、查詢工作集同量級，單機完全可承受，不需 index；超過約百萬筆再評估 IVF_PQ。

## 重要限制（誠實揭露）
- 語料僅 312 文字 chunk + 30 圖片；題庫 50 題（28 文字、10 中文查英文、12 圖片），題庫於跑分前凍結：SHA256 `{R["queries_gold_sha256"]}`（唯讀）。差異 ≤ 0.04 不應視為有意義。
- 342 筆資料**對 IVF index 太小**（LanceDB 提示 342<512 筆不具意義）；IVF_PQ/SQ 的 hit/延遲只證明「可建、可查」，不代表 100k 的召回，需 M14 以真實量級重驗。延遲 p50 皆 <4 ms，是呼叫開銷，**未外推**。
- 這是調參集等同評估集（題庫由我依語料撰寫），沒有保留集；圖片 gold 有多張近似圖採 any-of。
- **Tantivy**：LanceDB 0.42.1 已移除 Tantivy 整合（`Tantivy-based FTS has been removed`），混合實驗改用 LanceDB 原生 FTS；另以 tantivy-py 0.27.0 獨立跑 BM25 對照（hit@5 {R["fts"]["tantivy_py_standalone"]["bm25_only"]["hit@5"]}，原生 {R["fts"]["native"]["bm25_only"]["hit@5"]}，結果接近）。中文以 bigram 預切詞。
- 向量為 bfloat16 推論後的 2048 維 float32 原始向量，只產生一次；其他維度為截斷後重新 L2 正規化（MRL），沒有重跑模型。

## 環境
- lancedb **{R["lancedb"]}**、pyarrow {R["pyarrow"]}、tantivy {R["tantivy"]}、torch 2.14.1+cu130（與 ComfyUI 同版，RTX 5080 sm_120 GPU 運算驗證通過）、torchvision 0.29.1+cu130（補裝，sentence-transformers 影像處理必要）。
- 模型：Qwen/Qwen3-VL-Embedding-2B（revision 9f2f7e710d6d）、Qwen/Qwen3-VL-Reranker-2B（revision 4bd860ac4f15），皆 Apache-2.0，已 `ai-models ingest` 至 `/mnt/c/ai_models/llm/embedding/qwen3-vl-{{embedding,reranker}}-2b-1.0/bf16`。
- 主程式（bench.py）不 import torch；GPU 工作在子行程，依 PCI bus id 鎖定 RTX 5080，ComfyUI /queue 為空才啟動，結束即退出。

## GPU worker 紀錄（均無 OOM、VRAM 皆在 5 秒內回基線）
| worker | VRAM 基線 MiB | 峰值 MiB | 秒 | MemAvailable | 退出後 VRAM |
|---|---|---|---|---|---|
{W}

## 儲存矩陣（lancedb_m14_1_test，342 筆；IVF 參數 partitions=2）
{tbl}

## 100k 筆推估（解析式，非實測）
{chr(10).join(X)}
int8 僅列理論值，但 LanceDB {R["lancedb"]} 不可查詢。完整表見 raw/extrapolation_100k.json。

## 依賴與後續（給 M14）
- M14 向量欄位用 `fixed_size_list<float16>[1024]`；寫入時由 2048 維原始向量截斷＋重新正規化，原始 2048 維可另存冷備份以便日後改維度。
- 重排為每次查詢額外 GPU 載入模型（本次 1383 對約 41 秒含載入），常駐查詢需由 gpu-lease-scheduler 排程。
- **H3 對接點**：未動 H3 程式、DB、systemd；H3 報告 chunk 可直接進同一索引；之後 H3 Studio 的素材檢索可共用此格式。
"""
open(B+"/m14_1_report.md","w").write(rep)
json.dump({"dims":1024,"dtype":"float16","index":"flat (no ANN index at <=100k; IVF_PQ re-evaluate at >=1M)","reranker":"on (Qwen3-VL-Reranker-2B, top20->top5, English instruction)","hybrid_bm25_rrf":"off for image-capable queries; optional for text-only",
 "int8":"not usable in LanceDB 0.42.1","lancedb_version":R["lancedb"],"embedding_model":"Qwen/Qwen3-VL-Embedding-2B@9f2f7e710d6d","reranker_model":"Qwen/Qwen3-VL-Reranker-2B@4bd860ac4f15","queries_gold_sha256":R["queries_gold_sha256"]},open(B+"/decision.json","w"),indent=1)
print("ok")
