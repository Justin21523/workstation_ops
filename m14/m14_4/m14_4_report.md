# M14-4 rag-mcp 驗收報告

## 結論

- **沒有觸發停止條件**：C2、CPU fallback 期間生圖都成功（共 4 次 img-gen，全部 rc=0），無 OOM（kernel journal 與各 log 未見）；C3 引用的 27 個路徑 **100% 真實存在**，沒有編造。  
- rag-mcp 已註冊進 Hermes（default profile），4 個工具 Discord 自動放行；m13\_4 preflight **PASS**。  
- **C4（Discord 私訊實測）通過，但第一次失敗**（見驗收表）；C1、C2、C3、C5 已實測。  
- C3 正確來源：人工判定 **8/10**（機械式「是否引用預期檔名」只有 5/10，差異與 Q4、Q5 見下）；Hermes 實際用到 rag 工具的只有 6/10。

## 0\. M14-3b 收尾

- 0a：你說的「inbox 裡從 closure 切出來的測試音訊」在 M14-3b 的 B6 undo 之後已經刪除（索引裡 inbox 音訊 0 筆、audio 101 筆全是 h3\_reference，本來就帶 `test_asset`），所以**沒有東西可補 tag**。降權規則已在查詢端實作：`test_asset` 內容的分數乘 0.5（有重排時先 sigmoid 再乘，因為重排原始分數可為負，直接乘會變成加分），`include_test=true` 取消。  
- 0b：`ai-inbox rekeyframe`（新子命令，只重做 h3\_reference 兩支影片的關鍵幀，語音 chunk 不動，單一 BATCH 租約）。規則：場景 \>15 秒時切成約 10 秒一段，每段取中間幀。結果：E2E-3 由 6 張變 **42 張**、closure 1→1；舊 7 筆關鍵幀 chunk 已移除（LanceDB／state／shard／圖檔），LanceDB **1034 列＝1034 個不重複 chunk\_id＝state 1034，pending 0**（998−7+43）。證據 `evidence/0b_*`。

## 1\. gpu-lease INTERACTIVE（備份 `.bak_m14_4`）

- 核發：ComfyUI 佇列空、無 HIGH（含排隊中）、NVML 可用 VRAM（扣掉其他租約預估還會用的量）≥8 GiB、無 llm\_switching、無未知 GPU 程序、旗標未停用。**無閒置視窗、無冷卻。** 同時最多 1 個；可與 BATCH 並存，合計估算（`INTERACTIVE_EST_GIB`\=9、`BATCH_EST_GIB`\=8）超過可用量就不核發（BATCH 方面也扣掉 INTERACTIVE 預估用量）。  
- 客戶端帶 `wait_s`（worker 用 1 秒）：逾時 daemon 立刻回 `denied`＋原因，不阻塞。實測第二個 INTERACTIVE 在 1.001 秒被拒（`interactive_lease_active`、`vram_free`）。  
- 搶佔與 BATCH 相同（HIGH／ComfyUI 佇列／未知 PID → SIGTERM → 8 秒 SIGKILL）。`gpu-lease status` 新增 `interactive_reasons`（空＝現在可核發）。  
- 調整：`COMFY_POLL_S` 與 `TICK_S` 由 1.0／0.5 降到 0.2（寫在 gpu-lease.env），讓搶佔偵測更快；對 BATCH 也生效，只是偵測更早。SKILL 已同步（gpu-lease、rag、rag-query）。

## 2\. 查詢 worker 與 rag-mcp

- `qworker.py`（獨立行程，rag venv）：`--mode gpu` 取 INTERACTIVE 租約後載入 Embedding（重排模型第一次要重排時才載入並常駐），UNIX socket `/run/user/1000/rag-qworker-gpu.sock`，閒置 300 秒退出；SIGTERM 由專用 sigwait 執行緒 `os._exit(75)`，不受主執行緒在 CUDA 呼叫中影響。`--mode cpu`：bf16 載入、不重排、結果 `mode=cpu_fallback`。  
- 主 MCP server（`rag_mcp.py`，stdlib JSON-RPC＋lancedb，**不 import torch**，`rag_status` 回報 `server_imported_torch=false`）路由：熱機 GPU worker → 向 lease 問 `interactive_reasons` 為空才啟動 GPU worker → 否則 CPU worker。worker 以 `systemd-run --user --scope`（MemoryMax 14G）獨立啟動，避免被 hermes-gateway 1.5 GiB 的 cgroup 限制殺掉。  
- CPU fallback 實測：載入 3 秒、worker RSS 峰值 **3.66 GiB**、MemAvailable 約 36 GiB，所以**常駐**（防呆規則：RSS\>8 GiB 或 MemAvailable\<20 GiB 才改單次查詢；已用環境變數強制觸發驗證：答完即退出，證據 `C1_cpu_guard_oneshot.log`）。注意權重是 mmap，載入完 RSS 只有 1 GiB，要查詢後才到 3.7 GiB，所以防呆在每次查詢後重新判斷。  
- 4 個工具：`rag_search`、`rag_keyword`（FTS 候選＋必含原字串過濾，找不到回空陣列，不給模糊近似）、`rag_get`（全文＋前後文）、`rag_status`。每筆結果含 file\_path、title、timestamp\_start/end、speaker\_id、truth\_scope、score、mode，另有 chunk\_id、test\_asset、note（非 canonical 說明）。每次呼叫記錄在 `agent_audit/rag_mcp_YYYYMMDD.jsonl`。

## 3\. Hermes 接入

- `hermes mcp add rag`（config 備份 `.bak_m14_4`）；工具全名 **`mcp__rag__rag_search／rag_keyword／rag_get／rag_status`**（有 server 前綴，已用 preflight 與 guard 實呼叫確認）。`platform_toolsets.discord` 加入 `rag`；`tools.tool_search.enabled` 維持 true。  
- discord-guard：4 個全名列入 ALLOWED，`classify_tool` 明確回 auto；實測四個 auto-allowed、`mcp__rag__rag_delete` 與未加前綴的 `rag_search` 都被硬拒（`evidence/D_guard_decisions.txt`）。  
- trusted skill `rag`：回答一定附 file\_path 與時間戳；非 canonical／test\_asset 要說明；不可編造路徑；cpu\_fallback 要註明沒重排。  
- 發現：gateway 會自動接上新註冊的 MCP server（不需重啟）；但已在執行的 server 不會重新載入程式（改 code 後要結束舊行程，Hermes 自動重連）。**discord-guard 的改動必須重啟 `hermes-gateway.service` 才生效**（C4 第一次失敗的原因）。

## 驗收

| 項目 | 結果 |
| :---- | :---- |
| **C1 延遲**（經真實 MCP stdio server，38 題 M14-1 文字題） | 熱機 GPU：**自動重排 p50 0.549 s／p95 0.81 s**（max 0.95）；不重排 p50 0.015 s／p95 0.017 s。冷啟動（無 worker、檔案快取已熱）第一次查詢 **4.9 s**（含 worker 啟動與載入）；全冷（快取被清）會更久，未測。**CPU fallback（img-gen 生 3 張圖期間，31 次查詢，其中 28 次 ComfyUI 忙碌）**：全部 `cpu_fallback`；CPU worker 冷啟 3.7 s，之後 p50 **0.122 s**／p95 0.159 s。img-gen 3/3 成功（每張 8.1 s，與平常一致）。 |
| **C2 搶佔**（熱機 worker＋重排模型約 8.6–8.9 GiB VRAM，送 img-gen，3 次） | ComfyUI 佇列變非空後 **0.29／0.38／0.46 s worker 退出**、VRAM 釋放 0.25／0.34／0.42 s；lease 稽核 sigterm→pid 消失 0.2 s，無 SIGKILL；3 次生圖都成功。 |
| **C3 Hermes 問答**（`hermes -z`，10 題） | 引用路徑 27 個**全部存在（0 個不存在）**。正確來源：人工判定 8/10（Q1、2、3、6、7、8、9、10）；**Q4 不算對**：Hermes 回報目前 Hermes 內建指令實測 90 個／封鎖 27 個，與報告的 105／23 不同，引用的是程式碼而非 m13\_4c\_report.md（它有說明差異，但沒回答原問題的數字）；**Q5 不算**：數字正確但引用 m13\_6b/files/ws-watch 程式碼，不是預期的 m13\_6\_report.md。音訊題 Q7（closure「I am starving」約 4.8 s）、Q8（E2E-3 燉菜台詞 35.46–39.60 s）時間戳正確，且都註明 test\_asset。Q10 回覆的關鍵幀（E2E-3 0–5.2 s，圖檔路徑真實存在）Hermes 自己看過圖，我看過 rag 回傳確認一致。 |
| **C5 唯讀** | 4 個工具沒有任何寫入／刪除路徑（lancedb 只呼叫 search／to\_arrow；state.sqlite 以 `mode=ro` 開啟；worker 只讀索引）；server 不接受未列的工具名。`rag_get` 不存在的 chunk\_id →「chunk\_not\_found」乾淨訊息（isError），格式錯誤／注入字串 →「invalid\_chunk\_id」（`evidence/C5_*`）。 |
| **C4 Discord** | **第一次失敗、重啟 gateway 後通過。** 第一次（17:45）：`discord-guard hard_deny tool=mcp__rag__rag_search／rag_keyword「沒有開放」`——gateway 啟動時就載入了舊版 guard，我改的 ALLOWED 不會熱載入，Hermes 改用其他工具作答（沒用到 rag）。我重啟 `hermes-gateway.service` 後 Justin 再問同一題（17:48）：`discord-guard auto tool=mcp__rag__rag_search／rag_get`，沒有核准按鈕；rag 稽核 `mode=gpu`；回答「Alberto 說他餓在 3.6–6.0 秒（I am starving. 4.79–5.95）」，附 `H3_3c_closure_preview.mp4` 路徑，註明 SPEAKER\_00 是匿名標籤、「Alberto」為依內容推測、資料是 test\_asset／observed 非 canonical；引用的 closure\_live\_summary.json、closure\_report.md 皆存在。 |

## 限制與誠實說明

- **Hermes 不一定選 rag**：10 題中 Q3、Q4、Q5、Q9 它改用 terminal／檔案工具（直接 grep 或 git），Q1 第一次嘗試也是（`evidence/C3/attempt1_no_tool_use/`，後來 skill 描述改成「優先用 rag」才改用）。rag 只是工具箱的一員，模型自己決定要不要用。  
- 第一輪 C3 曾被我誤中斷（舊的批次腳本沒被殺乾淨、與我重啟 MCP 重疊），那輪作廢（`attempt2_interrupted/`），上表為重跑後的完整一輪。  
- 冷啟動只測了檔案快取已熱的情況。ComfyUI 剛跑完時殘留模型會佔 VRAM，INTERACTIVE 要「可用 VRAM ≥8 GiB」才核發，所以生圖剛結束的一小段時間仍走 CPU（本次實測結束後馬上就能拿到 GPU）。  
- 關鍵幀只有嵌入、沒有 caption；排序靠圖文對齊。E2E-3 現有 42 張，但只問過一題。  
- 說話者標籤匿名；「Alberto」是 Hermes 依內容與 closure\_ingest 推定，不是系統知道。

## H3 對接點

H3／ComfyUI 一入列，熱機 worker 在 0.3–0.5 秒內讓出 5080（已用 img-gen 實測 3 次），查詢自動改 CPU，不影響渲染；INTERACTIVE 不會壓過 HIGH。H3 預覽影片的台詞與畫面現在可由 Hermes 經 rag 查到（標為 test\_asset，不是 canonical）。