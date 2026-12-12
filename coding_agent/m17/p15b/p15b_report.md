# M17 P1-5b 報告：底座修復＋模型路由重構＋進階題庫 Grader＋P2-1 前置核對

- **起點 commit**：`c95344e`（已於 `origin/master` 同步；見下方 `post-commit` 非同步推送調查）
- **核心原則**：不跑動輒 1–2 小時的長遊戲生成，集中運用工程能力在一輪內根治 P1-5 發現的 4 項底座痛點，並備妥進階工程題庫與 P2-1 視覺定位核對表。
- **紅線檢查**：0 違規（未動 sudo、未讀密鑰/env、未動 `:8080`/`:8081`/H3/`agent-guard-w2`/`real_gate`/保護資產、`katerc` SHA256 與 `fcitx5`／視窗數維持不變）。

---

## Git `post-commit` 推送調查
- P1-5 結束時誤以為 `c95344e` 未推上 `origin/master`，實測查明 `/home/justin/.local/share/git-hooks/workstation_ops/post-commit` 以背景子行程（`&` + `disown -a`）非同步執行 `git -C "$ROOT" push origin HEAD`。
- `git commit` 後立刻查詢 `git log` 會與背景推送競態；實測目前 `c95344e` 已確實在 `origin/master`（非 hook 失敗）。

---

## 步驟 1：根治 `BASH_FUNC_*` 污染與 `:8083` 假 `FAILED`
1. **根因與清理**：`/home/justin/.bashrc`（lines 217–222）source 的 `/home/justin/.gpu_switch.sh` 原含有 `export -f use_amd use_nvidia gpu_status`（及一處筆誤 `us 2>/dev/null || true`），導致子 shell 持續噴出 `/bin/bash: error importing function definition`。已移除 `~/.gpu_switch.sh` 之 `export -f` 與筆誤（備份 `.before_p15b`），並於 `/home/justin/.local/bin/pi-local`、`/mnt/c/ai_tools/agent-gate/code-run`、`/mnt/c/ai_tools/ai-launcher/ai-orchestrate` 啟動子程序時主動過濾 `BASH_FUNC_*`。
2. **`tracebuf.py` 改良**：重構 `/mnt/c/ai_tools/ai-llm/sidecar/tracebuf.py`（同步回 `coding_agent/m17/sidecar_src/tracebuf.py`）：`is_tool_error()` 濾除無害 `BASH_FUNC` 雜訊並優先依據 `[is_error]`、非零 exit code、Traceback／行首 `Error:`、`HTTP 4xx/5xx` 判定錯誤，不再將 `0 failed` 誤判為 `FAILED`；同時新增 `lines` 行數欄位與完整結果 `full`（上限 32 KiB），摘要維持 2 KiB 上限避免洗版。
3. **驗證**：實跑 `pi-local` 3 次正常 bash 指令與 2 輪 `ai-orchestrate` 冒煙測試，子程序 `0` 次函式匯入錯、`:8083` 全部 9 個 session（42 turns）均顯示 **`errors: 0`**。

---

## 步驟 2：升級 `:8083` Trace UI 為 Claude Code 級 Diff 與摺疊體驗
- 修改 `/mnt/c/ai_tools/ai-llm/sidecar/trace_ui.html`（備份 `.before_p15b`，同步至 `coding_agent/m17/sidecar_src/`）：
  - 支援解析 `pi-local` 的 `edit` `edits: [{ oldText, newText }]` 陣列、頂層 `oldText/newText`、`patch/diff` 與 `write` `content`，渲染目標路徑、`+N / -M` 統計徽章、雙欄行號與綠底 `+` / 紅底 `-` 統一 Diff 區塊。
  - raw JSON 參數改為預設收合的 `Raw JSON` `<details>`；工具輸出 > 15 行預設顯示頭 6＋尾 6 行並附「Expand all N lines」按鈕。
- 補上 `test_tracebuf.py` 對應單元測試，`pytest` 全套 **`27 passed, 12 subtests passed in 0.06s`**；Playwright 實測 `0 console error`，見證截圖 `coding_agent/m17/witness/p15b_trace_ui_diff.png`（已鏡像至 `/mnt/backup6tb/m17_witness_p15b_20261212_211844/`）。

---

## 步驟 3：`ai-orchestrate` 模型路由重構與真實 `tok/s` 實測
- 修改 `/mnt/c/ai_tools/ai-launcher/ai-orchestrate`（備份 `.before_p15b`）：
  - 支援 `--planner-engine iq3s|q6`、`--worker-engine iq3s|fast|q6`（保留舊旗標別名），將預設值改為 **`planner=iq3s`、`worker=iq3s`**。
  - `--worker-engine fast` 自動將預設併發鎖為 **`1`**（仍硬鎖 `<= 2`）；當 `iq3s` 連敗 2 輪或審查回報 `"escalate": true`（精密邏輯／數學 bug）時，經 `engine-switch`（含 H3 與 `gpu-lease` 檢查）升級至 `q6` 除錯。
- **極簡冒煙與 `tok/s` 實測表**（數據取自 `:8083/api/session/<sid>` `turn_list`）：

| 模式 / Session | Effective Concurrency | Turn 數 | `tok/s` Min | `tok/s` Avg | `tok/s` Max | 引擎切換開銷 | 結果 |
|---|---|---|---|---|---|---|---|
| 預設全 `iq3s`（`p15b-smoke-iq3s`） | 2 | 39 | 53.60 | **66.21** | 89.80 | **0s**（0 switches） | **PASS**（244.6s，0 errors） |
| 單路 `fast`（`p15b-smoke-fast`） | **1**（自動鎖 1） | 3 | 84.30 | **89.63** | 96.80 | 124s（`iq3s→fast`）+ 29s（`fast→iq3s`）= **153s** | **PASS**（子任務 9.8s / 總 204.4s） |

> 結論：單路 `fast` 確實穩定跑出 **84.3–96.8 tok/s（均 89.63 tok/s）**，但單次 `iq3s ↔ fast` 冷啟動來回耗時 **153 秒**；因此日常預設雙皆 `iq3s`（125B MoE 均 66.21 tok/s、零切換延遲）具明顯架構優勢。

---

## 步驟 4：3 套進階工程題庫 Grader `--selftest` 與 P2-1 視覺定位前置核對

### 4.1 工程驗證題庫（`coding_agent/m17/p15b/graders/`，`--selftest` 全過）
| 題組 | 路徑 | 考核重點 | Starter（原題） | Reference（參考解） |
|---|---|---|---|---|
| 題 1：多模組非同步 API 管線 | `bench1_async_pipeline/grade_bench1.py` | TokenBucket 競態鎖、等距指數退避＋抖動、`retry_after`、`FatalAPIError` 快敗、Semaphore 限流與序號保留 | **FAIL**（6 errors，tokens 超借至 `-9.9985`） | **PASS**（`exit=0`，concurrency=3，21 attempts） |
| 題 2：3D 空間幾何與跳躍物理 | `bench2_3d_physics/grade_bench2.py` | 右手 Y-up、YXZ Euler 四元數、`slerp(q,-q)` 最短路徑、AABB 最小推離向量、跳躍正負號與拋物線 | **FAIL**（10 errors，包含 `vel.y=-8.0` 負號錯） | **PASS**（`exit=0`，`max_y=1.5333m`，`slerp_dot=1.0`） |
| 題 3：跨檔重構與效能基準 | `bench3_refactor_perf/grade_bench3.py` | 消除 4 檔重複 regex、抽共用 `tokenizer`、實作倒排 `postings` 索引並於 6000 docs / 150 queries 達 `<0.10s` | **FAIL**（`query_s=0.4625s`，重複 regex） | **PASS**（`exit=0`，`query_s=0.0071s`，**約 65x 加速**） |

### 4.2 P2-1 本地 GUI 視覺定位前置核對（只查不下載大檔）
- **本機 OCR / Runtime 檢查**：
  - `rapidocr_onnxruntime` / `rapidocr`：**未安裝**（`/usr/bin/python3`、`ai_env`、`rag/venv` 皆無）。
  - `ai_env` 已具備 `onnxruntime 1.23.2`、`cv2 4.11.0`、`PIL 10.4.0`。
- **Hugging Face 4 模型可用性、大小與授權表**：

| 目標名稱 | 官方 / 社群實際 Repo | GGUF 可取得狀態 | 精確檔案大小 | 授權（License） | 備註 |
|---|---|---|---|---|---|
| `Indeed-UI-8B` | 原版 `Indeed-UI-8B`：**not found**；社群僅 `ticktackkk/Indeed-UI-8B-FP8`（官方只有 `intelligence-indeed/Indeed-UI-32B`） | **8B GGUF：not found**（32B 社群有 `mradermacher/Indeed-UI-32B-GGUF` `Q4_K_M` 19.76 GB） | FP8 整包 **10.61 GB** | `other`（32B repo 未標） | 8B 版僅有 vLLM compressed-tensors FP8，無 GGUF |
| `KV-Ground-GuiOwl1.5-8B` | 實際名：`vocaela/KV-Ground-8B-BaseGuiOwl1.5-0315` | **有**：`mradermacher/KV-Ground-8B-BaseGuiOwl1.5-0315-GGUF`（另 `GUI-Owl-1.5-8B-Instruct-GGUF` 亦在） | 原版 **17.55 GB**；GGUF `Q4_K_M` **5.03 GB** / `IQ4_XS` **4.59 GB** + `mmproj-Q8_0` **752.3 MB** | **`cc-by-nc-sa-4.0`**（非商業授權！基底 `GUI-Owl-1.5-8B-Instruct` 為 `mit`） | 注意 NC 授權條款限制 |
| `UI-Venus-2-9B` | `inclusionAI/UI-Venus-2-9B` | **有**：`bartowski/UI-Venus-2-9B-GGUF`、`mradermacher/UI-Venus-2-9B-GGUF` | 原版 **18.84 GB**；bartowski `Q4_K_M` **5.91 GB** (`mmproj-f16` **918.2 MB**) / mradermacher `Q4_K_M` **5.63 GB** (`mmproj-Q8_0` **624.2 MB**) | **`apache-2.0`**（GGUF repo 標示；官方 repo 欄位空白） | Qwen3.5-9B 基底，生態完整 |
| `Holo2-4B` | `Hcompany/Holo2-4B` | **有**：`mradermacher/Holo2-4B-GGUF`、`mradermacher/Holo2-4B-i1-GGUF` | 原版 **9.67 GB**；GGUF `Q4_K_M` **2.72 GB** / `IQ4_XS` **2.49 GB** + `mmproj-Q8_0` **454.0 MB** | **`apache-2.0`** | 體積最小、可快速載入 |

---

## 步驟 5：系統完整性與見證確認
- 實體桌面：`katerc` SHA256 `e3485111b8208387d385e0392916ecf176bdf05006782abb8a3eb0f88ded2fc2`、`fcitx5` PID `5875`、視窗數 `9`（無異常殘留）。
- Active AI Engine：`iq3s`（`:8082` Sidecar + `:8083` Trace 正常運行，`27 passed`）。
- 6TB 見證鏡像：`/mnt/backup6tb/m17_witness_p15b_20261212_211844/`（`sha256sum -c` OK）。
