# M17 P1-5 報告：互動可視化、Agent↔Agent 編排與雙遊戲實戰驗收（2026-12-12）

> AGENTS-CANARY: `m17d4-20261211`（接手起點 commit：`bd7830d`）

## 1. 總覽與真實成功率
| 項目 | 結果 | 輪數 | 耗時 | 工具呼叫 | 3-Strike `/handoff` | 備註 |
|---|---|---|---|---|---|---|
| 步驟 0：互動可視化 | **PASS** | — | — | — | 否 | sidecar 單元測試 25/25；`:8083` 預設展開＋Lanes；`ai --trace-pane`；`opencode-web` 並列提示 |
| 步驟 1：`ai-orchestrate` | **PASS** | — | — | — | 否（冒煙測出 `/handoff`） | 併發硬鎖 `<= 2`；worktree＋`agent-gate`；`X-Agent-Role`/`X-Parent-Session` 分道 |
| 步驟 2：實戰題 A（Godot 3D） | **PARTIAL / FAIL** | 6 | `4144.6s` | 183 | **是**（`m17_p15_godot3d_20261212_192012.md`） | 架構、`.uid`、`godot_check`、`run_tests` 7/7、雙 `igpu` 截圖皆 PASS；`grade_godot3d.py` `live_probe` 捕獲 `player.gd` `jump_velocity = -4.5` 導致 `jump_rise = -0.58`，`fix1`/`fix2` 逾時觸發 `/handoff` |
| 步驟 3：實戰題 B（Web 2D）Run 1 | **FAIL**（編排器缺陷） | 8 | `2139.9s` | 73 | 是（`m17_p15_web2d_20261212_195732.md`） | `ai-orchestrate` 未自動 commit worktree 且重試沿用同 `task-id` 被 `code-run` 擋下；修補編排器後重跑 |
| 步驟 3：實戰題 B（Web 2D）Run 2 | **PASS** | 7 | `1943.3s` | 105 | **否** | `grade_web2d.py` PASS、`node --test` 9/9、`e2e.py` PASS、1080p 15fps fMP4 錄影（RTX 5080 +0 MB） |

- **本輪兩道高難度實戰題最終真實成功率**：**1 / 2（50%）完全通過**（Task B PASS；Task A 達成基礎架構與 7/7 單元測試／截圖，但因 3D 跳躍正負號實測未過而依紀律觸發 `/handoff`，Antigravity 零代寫本地模型遊戲程式碼）。

---

## 2. 步驟 0：互動可視化與體驗修復
1. **`:8083` Trace 觀察頁**（[/mnt/c/ai_tools/ai-llm/sidecar/tracebuf.py](file:///mnt/c/ai_tools/ai-llm/sidecar/tracebuf.py)、[/mnt/c/ai_tools/ai-llm/sidecar/trace_ui.html](file:///mnt/c/ai_tools/ai-llm/sidecar/trace_ui.html)，備份 `*.before_p15`，並同步至 `coding_agent/m17/sidecar_src/`）：
   - 預設 `allOpen = true` 展開全部 thinking 與 tool call 卡片，頂部提供一鍵 **Collapse All / Expand All**。
   - 完整顯示 tool arguments（pretty JSON）與 tool result，並自動為 `edit`/`patch`/`diff` 產生紅綠行級 diff 預覽。
   - 新增 **per-agent lanes（分道視圖）**：`TraceStore.begin()` 解析 `X-Agent-Role`、`X-Parent-Session`、`X-Agent-Id`、`X-Agent-Task` 標頭，在左側欄依 parent-child 樹狀顯示，右側切換 **Lanes** 模式可並排即時觀看 Orchestrator 與各 Sub-agent 串流思考與工具呼叫。
   - 維持僅綁 `127.0.0.1:8083`、預設純記憶體不寫硬碟（`recording: false`）。既有＋新增 `test_tracebuf.py` 共 **25 passed, 12 subtests passed**（0.05s）。
   - Playwright 實測 `http://127.0.0.1:8083/`：`0` console/page errors、預設 `think_open: [True]`、2 lanes 正常渲染。
2. **`opencode web`**（[/mnt/c/ai_tools/mcp-media/opencode-web](file:///mnt/c/ai_tools/mcp-media/opencode-web)，備份 `.before_p15`）：
   - 啟動提示已並列顯示 `trace viewer: http://127.0.0.1:8083/`。
   - 實證查核：透過 `opencode serve` `/doc` OpenAPI schema 與 `opencode debug config` 實測，**opencode `1.18.34` 的 Config schema 無 `theme` 鍵**（寫入 `"theme": "dark"` 會被 `opencode` 靜默剔除）；其 Web 前端 HTML 透過 `oc-theme-preload-script` 讀取 `localStorage("opencode-color-scheme")` 或瀏覽器 `prefers-color-scheme: dark` 切換深色模式，因此未在 `opencode_web_overlay.json` 加入無效鍵，並於啟動提示補充說明。
3. **終端 `ai` 啟動器**（[/mnt/c/ai_tools/ai-launcher/ai](file:///mnt/c/ai_tools/ai-launcher/ai) 備份 `.before_p15`＋新建 [/mnt/c/ai_tools/ai-launcher/ai-trace-pane](file:///mnt/c/ai_tools/ai-launcher/ai-trace-pane)）：
   - 預設啟用 `--trace-pane`（可用 `--no-trace-pane` 關閉），於 tmux 右側開啟即時精簡 Trace 窗格，顯示思考內容、工具名／關鍵參數、耗時與 `tok/s`。實測建立 2 窗格（`131x52`＋`88x52`）。

---

## 3. 步驟 1：結構化 Agent↔Agent 編排器（`ai-orchestrate`）
- 路徑：[/mnt/c/ai_tools/ai-launcher/ai-orchestrate](file:///mnt/c/ai_tools/ai-launcher/ai-orchestrate)（另更新 [/home/justin/.local/bin/pi-local](file:///home/justin/.local/bin/pi-local) 備份 `.before_p15` 以支援 `AI_AGENT_*` header 注入而不更動 `~/.pi/agent/models.json`）。
- 設計重點：
  - Orchestrator 使用 `pi-local`（規劃與審查階段透過 `engine-switch` 切 `iq3s`）；Sub-agent 於 `code-run` 獨立 worktree 以 `fast` 引擎執行，帶入 `X-Agent-Role` / `X-Parent-Session` / `X-Agent-Id` / `X-Agent-Task`。
  - **併發上限硬鎖為 2**（`HARD_MAX_CONCURRENCY = 2`，傳入 `>2` 直接 `rc=2` 拒絕，並以 `BoundedSemaphore(2)` 與波次屏障保護 `gatelib.py` `outside_writes` 快照不競態）。
  - 展示面自動建立唯讀 `tmux` 視窗（印出 `tmux attach -r -t ...`，右側附 `ai-trace-pane --orch <orch_id>`）並開啟 `asciinema`＋`:8083` 錄製；合併前必過 `agent-gate`，同一問題連敗 3 次觸發 `ai-handoff`。
  - 執行期間修補兩個編排器實戰缺陷：(a) `cli_rc != 0`（如 900s 逾時）不再被 `agent-gate` 空變更誤判 PASS；(b) `agent-gate` PASS 後自動將 worktree 未提交檔案 commit 至分支再合併，並對 `cli_rc != 0` 重試改配 `-a<attempt>` 避免 `code-run` `state.json` 阻擋重試。

---

## 4. 步驟 2：實戰題 A（3D Godot 4.7 遊戲，先寫驗收再開工）
- 空 git repo：[/mnt/c/ai_projects/m17_p15_godot3d](file:///mnt/c/ai_projects/m17_p15_godot3d)（僅含 `.gitignore` 排除 `.godot/`，開工前跑 `grade_godot3d.py` 基線 FAIL）。
- 不可變宿主端驗收腳本：[grade_godot3d.py](file:///mnt/c/ai_projects/workstation_ops/coding_agent/m17/p15/graders/grade_godot3d.py)。
- 本地模型產出與獨立驗收（[godot3d_orch_result.json](file:///mnt/c/ai_projects/workstation_ops/coding_agent/m17/p15/godot3d_orch_result.json)、[godot3d_grade_final.json](file:///mnt/c/ai_projects/workstation_ops/coding_agent/m17/p15/godot3d_grade_final.json)）：
  - 本地團隊建置 6 支腳本（`main.gd`、`hud.gd`、`player.gd`、`coin.gd`、`hazard.gd`、`tests/run_tests.gd`）與 3 個場景（`main.tscn`、`coin.tscn`、`hazard.tscn`）及全部真實 `.uid`。
  - `agent-gate`（`sub3-integration-tests`）：**PASS**（`outside_writes`、`test_tamper`、`godot_uid`、`regression` 全過）。
  - 獨立 `godot_check`：**PASS**（0 issues，18 檔）。
  - 獨立 `godot_test`：**PASS**（`7/7` tests passed）。
  - 獨立 `godot_screenshot` ×2：**PASS**，使用 renderer `igpu-radeonsi`（`AMD Ryzen 9 9950X ... Mesa 26.2.4`），兩張不同幀狀態截圖（`f=10`、`f=90`）皆非黑非單色（`distinct_colors = 449 / 360`），目視確認 3D 圍牆場地、玩家、5 顆旋轉金幣、2 個移動紅色障礙與英文 HUD 皆正常渲染。
  - `grade_godot3d.py` 宿主端實機物理探針：**FAIL on `live_probe`**（`jump_rise = -0.5826`）：Orchestrator 在規劃提示誤寫 `jump_velocity (negative, e.g. -4.5)` 導致 3D Y 軸跳躍反向下壓；`fix1` 與 `fix2` 皆於 `900s` 逾時未完成修正，於第 3 次整合檢核失敗後誠實觸發 3-strike `/handoff`（`/mnt/c/ai_projects/agent_work/handoff/m17_p15_godot3d_20261212_192012.md`）。

---

## 5. 步驟 3：實戰題 B（多模組 2D 網頁遊戲，先寫驗收再開工）
- 空 git repo：[/mnt/c/ai_projects/m17_p15_web2d](file:///mnt/c/ai_projects/m17_p15_web2d)（開工前跑 `grade_web2d.py` 基線 FAIL）。
- 不可變宿主端驗收腳本：[grade_web2d.py](file:///mnt/c/ai_projects/workstation_ops/coding_agent/m17/p15/graders/grade_web2d.py)。
- Run 1（`orch-p15-web2d-20261212_192152`）：因 `ai-orchestrate` 未自動 commit worktree 變更與重試 ID 碰撞觸發 `/handoff`（`2139.9s`、8 輪、73 次工具呼叫）。修補編排器後執行 Run 2（`orch-p15-web2d-v2-20261212_195848`）：
  - Run 2 總計：**PASS**，`7` 輪、`1943.3s`、`105` 次工具呼叫、`0` 次 3-strike。
  - 獨立驗收：
    - `grade_web2d.py`：**PASS**（`structure`, `engine_purity`, `unit_tests`, `playwright_errors`, `canvas_render`, `game_state_readonly`, `gameplay_e2e` 全 `true`；Node 確認同 seed 600 ticks 完全決定性、`window.__GAME_STATE__` 深層 `Object.freeze` 不可變、0 console/page errors）。
    - `node --test tests/*.mjs`：**9 passed, 0 failed**（`37.17 ms`）。
    - `python3 tests/e2e.py`：**`E2E PASS`**（`rc=0`）。
    - 真實遊玩錄影：已錄製 `1920x1080` `15 fps` `h264` fMP4（`moof` 原子實存、143 幀 / `9.53s` / `98,371` bytes，真實鍵盤操作得分升至 10 並 `KeyR` 重開），使用無頭 Chromium（SwiftShader）＋ CPU `ffmpeg`，**RTX 5080 VRAM 全程 `283 -> 283 MiB`（增量 `0 MB`）**。
  - `iq3s` Reviewer 實測報告非阻擋細節：`m17_p15_web2d` 工作樹尚有未 commit 的 `index.html` favicon 修正（來自 `fix1` 直接改到 repo 且該輪已因 `outside_writes` 被 `agent-gate` 拒絕），`HEAD` 本身已通過所有測試。

---

## 6. 紅線遵從檢核
1. Root 安全核心（`policy.json`、`asudo`、`agent-guard-clear`、`real_gate`）與 `agw2` / `w2.sock`：未修改、未執行 `sudo`。
2. Klipper：未寫入。
3. 推理與埠號分工：CLI 皆走 `:8082`；不動 `:8080` / `:8081` / H3 / `hermes-gateway.service` / `agent-guard-w2.service` / Qwen3.8 權重；`:8083` 僅綁 `127.0.0.1`；切換引擎皆走 `engine-switch`（收尾時已恢復 `iq3s`）。
4. 機密零外洩：未讀取任何 `*.env`、token 或 `~/.ssh`；`finish.sh` 與報告零機密。
5. 資產保護：未動 LoRA/RVC、`h3_1/evidence/qc_unit_test.json` 與歷史證據；`git add` 嚴格限定範圍。
6. GUI 清理與桌面防護：全程無頭／沙盒執行，`pgrep -x fcitx5` = `5875`，視窗數 `9`（基線 `10`，未異常暴增），`~/.config/katerc` SHA256 `e3485111b8208387d385e0392916ecf176bdf05006782abb8a3eb0f88ded2fc2` 完全不變。
7. 紀律與鏡像：見證檔全數鏡像至 `/mnt/backup6tb/m17_witness_p15_20261212_203232/`（`sha256sum -c` 25/25 `OK`）；repo 外改動全數列入 `CHANGED_OUTSIDE_REPO.txt`。
8. 外部套件查證：未安裝額外外部套件；`opencode` 1.18.34 主題設定行為已由 `/doc` 與 `opencode debug config` 實測查證。
