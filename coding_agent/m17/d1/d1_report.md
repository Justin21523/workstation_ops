# M17 Day 1（P1-Pre）報告：推理線材正規化 Sidecar

日期 2026-12-11。結論：Sidecar 上線、三引擎 12 格回歸「改造後」全數通過、無任何一格比改造前差；5 套 CLI 已改接並冒煙通過。

## 偏離規格（已經 Justin 同意）
- **Sidecar 埠改為 127.0.0.1:8082，不是 8081。** fast 引擎啟動時 compat-shim 會把 vLLM 容器發布在 127.0.0.1:8081（`ai-llm` 寫 `ENGINE_PORT=8081`），兩者會撞埠。Justin 選擇改用 :8082，不動既有服務。

## 步驟 0 核對（只查）
| 項目 | 實際版本 |
|---|---|
| opencode | 1.18.34（**1.x**，本輪不升級） |
| pi | 1.5.2 |
| omp（oh-my-pi，omp-local） | 19.4.9（`omp` 沒有獨立指令，走 omp-local） |
| hermes | v0.23.6 |
| openclaw | 2026.12.1（沒有 PATH 指令；程式在 /mnt/c/ai_tools/agent/openclaw，User=agent） |
| kwin-mcp | 0.12.0 |
| tmux | 3.6 |
| asciinema | 原本沒有；已用官方 v3.2.1 binary 裝到 ~/.local/bin（非 root，SHA256 與 GitHub release digest 一致） |

**OpenClaw 資安**
- CVE-2026-44109（GHSA-xh72-v6v9-mwhc，Feishu webhook，critical）影響 `< 2026.4.15`。版本號為年.月.序號，2026.12.1 較新 → **不受影響**。
- 以 `gh api` 取回 openclaw/openclaw 全部 723 則已發布 advisory：最新一則為 2026-11-19 的 GHSA-pw3x-g8v8-fvj2（high，影響 `>= 2026.9.2, < 2026.10.33`），2026.12.1 不在範圍內。**沒有任何一則涵蓋 2026.12.1。**
- 「12/6 ACP 越權」：**查無此項**。ACP 相關 advisory 最晚為 2026-09-11（GHSA-356g-m7rx-7pm3，影響 2026.7.1-2，已於 2026.8.1 修復）。v2 的說法無法證實。
- npm latest 為 2026.12.8，但因未受影響，**不升級**（沒有動 openclaw-safe-update）。
- **`openclaw security audit` 沒有執行**：state 位於 /home/agent（justin 不可讀），要跑必須經 sudo／agent-exec，而本輪禁止自行 sudo。待 Justin 決定要不要自己跑。

## 步驟 1 Sidecar
- 位置 /mnt/c/ai_tools/ai-llm/sidecar/（原始碼副本在 repo：coding_agent/m17/sidecar_src/）；`ai-llm-sidecar.service`（systemd --user，`RequiresMountsFor=/mnt/c`，只綁 127.0.0.1:8082，MemoryMax=256M，已 enable）。
- 非 chat completions 路徑一律逐位元組透傳（`/v1/models` md5 與 :8080 相同；`/v1/messages` 串流實測可用）。
- chat completions：(a) `reasoning` 與 `reasoning_content` 兩欄都給；(b) 串流安全狀態機，`<think>`、`<tool_call>`（JSON 與 Qwen XML 兩種格式）轉為正式欄位，標籤被切在 chunk 邊界也正確，未閉合 `<think>` 視為 reasoning，`<think>` 內出現 `<tool_call>` 視為隱含閉合；(c) arguments 修成合法 JSON object（尾逗號、code fence、單引號、未閉合括號、雙重編碼），缺漏或重複的 tool_call_id 補發唯一值，請求端也會補配對；(d) `enable_thinking`、`thinking.type`、`reasoning_effort` → `chat_template_kwargs.enable_thinking`（實測 q6 的 :8080 原生會忽略這些參數，經 Sidecar 才有效；iq3s、fast 原生支援 `reasoning_effort`，iq3s 保留原樣）。
- SSE 逐事件即時轉發；唯一的緩衝是 tool_call 的 arguments（必須整體驗證）與可能是標籤開頭的字尾。實測首事件 0.00 s，事件數與 :8080 相同。
- 不寫 prompt／回覆到磁碟，log 只有時間、引擎、路徑、是否串流、狀態碼、修正項目、耗時。
- 單元測試 17 項通過（含逐字元與 200 組隨機切點、三引擎錄下的 12 份原始串流／JSON fixture）。測試過程抓到並修正 1 個 bug：`</tool_call>` 被切在 chunk 邊界時漏判。
- 設計取捨：若上游已提供原生 reasoning，正文中的 `<think>` 視為字面文字不解析（否則使用者要求輸出 `<think>` 時答案會被誤吞成 reasoning）。

## 步驟 2 六關回歸（3 引擎 × 串流／非串流 × 有／無工具）
檢查項：HTTP 200、工具名稱、arguments 合法 JSON 且符合 schema、tool_call_id 閉環（用該 id 回送 role=tool 後第二輪回覆含結果）、正文無 `<think>`／`<tool_call>` 殘留、reasoning 有內容。

| 引擎 | 格 | 改造前 :8080 | 改造後 :8082 | reasoning 欄位 前 → 後 |
|---|---|---|---|---|
| iq3s | 串流＋工具 | 全過 | 全過 | reasoning_content → 兩欄 |
| iq3s | 串流 無工具 | 全過 | 全過 | 同上 |
| iq3s | 非串流＋工具 | 全過 | 全過 | 同上 |
| iq3s | 非串流 無工具 | 全過 | 全過 | 同上 |
| fast | 四格 | 全過 | 全過 | reasoning → 兩欄 |
| q6 | 四格 | 全過 | 全過 | reasoning_content → 兩欄 |

**誠實說明**
- 三引擎在我用的標準提示下，**改造前就沒有洩漏標籤**，因此唯一實際改善的是「兩個 reasoning 欄位都有」與 q6 的思考開關參數。`<think>`／`<tool_call>` 洩漏修復與 arguments 修復只在單元測試（合成案例）驗證，**沒有在真引擎上看到實際洩漏**；另用 5 種情境（中文、多工具、工具結果後續、純聊天）在三引擎各探測串流與非串流，同樣未出現洩漏。
- 每格只跑 1 次；模型耗時有波動（例如 iq3s 串流＋工具 7.8 s → 14.5 s 是生成長度差異，不是 Sidecar 延遲，另以固定提示比對首事件 0.00 s／總時間 4.31 s vs 3.72 s）。
- 切換流程：切換前確認 ComfyUI 佇列空、5080 使用率 0%、gpu-lease 無任何租約；順序 iq3s → fast（140 s）→ q6（23 s）→ iq3s，最後回到原本的 iq3s。H3（h3-studio）與 :8080 的服務全程 active，hermes-gateway 未重啟（NRestarts=0）。

## 步驟 3 改接 5 套 CLI（備份 *.before_m17d1）
| CLI | 改動檔案 | 冒煙（讀檔→改檔→回報） |
|---|---|---|
| opencode | ~/.config/opencode/opencode.json（baseURL） | PASS（Sidecar 5 次請求） |
| pi-local | ~/.pi/agent/models.json（ai-llm-local）＋wrapper 探測 BASE | PASS（5 次） |
| hermes-local | ~/.hermes/profiles/ailocal/config.yaml（**只改 ailocal profile**）＋wrapper BASE | PASS（4 次） |
| claude-local | wrapper BASE（走 /v1/messages 透傳） | PASS（health 計數 +6 證明流量經 Sidecar） |
| omp-local | /mnt/c/ai_tools/omp/agent/models.yml＋wrapper BASE | PASS（6 次；`enable_thinking` 被搬到 chat_template_kwargs 5 次） |

- 未動 hermes-gateway.service（default profile）。沒有任何 CLI 需要退回 :8080。
- 「思考內容顯示」：非互動模式不會顯示思考，改以 Sidecar 修正紀錄（`reasoning_field_mirrored`）佐證 reasoning 欄位有送達；互動畫面的思考顯示**尚未由人眼確認**，列入簽核欄。
- 還原：把各檔的 `*.before_m17d1` 複製回原檔；或 `systemctl --user stop ai-llm-sidecar`（CLI 會因探測失敗而提示，需先還原設定）。

## H3 對接點
無改動。H3 走 ComfyUI，不經 :8080／:8082；全程 H3 閒置且服務 active。H3 的 Planner 若日後要用 Sidecar，需另案評估（本輪沒有改 H3）。

## 已知限制
- `openclaw security audit` 未跑（需 sudo）。
- 真引擎洩漏案例沒有重現，修復路徑靠單元測試。
- 錄影用 `asciinema rec --headless`，內容是回歸腳本的輸出摘要，不含 prompt／回覆全文。
