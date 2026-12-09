# B2a 收尾（fix）報告：非同步渲染 ticket、每 job 獨立目錄、run_bpy 禁渲染、opencode 隔離量測

日期：2026-12-09。結論：1–4 全部完成並以真實執行驗收；工具仍是 6 個。

## 1. 非同步渲染
- `render_views` 建立 ticket 後，用 `systemd-run --user --scope -p CPUQuota=200%` 啟動獨立 worker（`blender_mcp.py --worker`），worker 在 `app.slice/run-p<pid>-i….scope`，不在 `mcp-gateway.service` 的 cgroup，閘道重啟不會殺它（實測見 4b；scope 的 `CPUQuotaPerSecUSec=2s`＝200%）。
- 同步最多等 `wait` 秒（上限 60，預設 55）；完成就直接回結果，否則回 `{ticket,status:"queued"|"running"}`。worker 用 `gpu-lease run --class BATCH` 排隊，看到「lease #N granted」才轉 `running`，結束後驗證（NVIDIA、無 llvmpipe/Mesa/AMD、四圖非全黑）→ `done`／`failed`。
- `read_log(ticket=…)`：status、排隊秒數 `queue_wait_s`、租約 `lease`、`verdict`／`problems`、`gpu`、四張圖路徑。無 ticket 時行為不變（job 日誌尾端）。
- `export` 不需要 GPU，維持同步。工具數 6。
- ticket 狀態檔在 `~/.local/state/blender-mcp/tickets/<client>/<ticket>.json`（沙盒內看不到），含 `pid` 與 `pid_start`（/proc starttime）；`queued`／`running` 但 worker 已不在（pid 不存在或 starttime 不符）→ 查詢時標成 `failed`，並釋放該 job 的存取授權；剛建立 30 秒內還沒寫 pid 的不算消失。
- 閒置回收：閘道回收 `create` 後端前會檢查該 client 是否還有存活的 queued/running ticket，有就不回收（`active_tickets`）。

## 2. 每個 job 獨立目錄
- 沙盒改掛 `--rw-dir create-<client>-<job>`（agent-exec 未改）。名稱總長限 41 字元（`create-<client>-<job>`），job 只能 `[a-z0-9-]`；過長會明確報錯。
- 因為 agent-exec 以唯讀掛載整個 `/work`，其他 job 目錄原本仍可被讀。做法：job 目錄靜止時 ACL 是 `user:agent:---`（沙盒使用者進不去），只有該 job 有 run 在執行時才 `user:agent:rwx`（有 flock 計數，多個並行 run 共用，最後一個結束才收回）。實測見 4c。
- 保留期限：閘道背景任務（每小時、啟動後 30 秒先跑一次；`MCP_GW_CREATE_RETENTION_DAYS` 預設 7）只刪 `agent_work/tool_out/` 底下**直接子層、非 symlink、名稱以 `create-` 開頭**、整棵樹最新 mtime 超過期限、且沒有存活 ticket 的目錄；超過期限的已完成 ticket 檔也會清。`retention_test.py`（假目錄）驗證：只有過期的 `create-*` 被刪；新的、有存活 ticket 的、混有新檔的、`clip-tag`、`other-create-x`、指向外部的 symlink（及其目標）都完好。另外在真實權限下確認 justin 可 `rmtree` agent 擁有的 job 檔案。已複製到 `evidence/` 的檔案不受影響。
- 一併清掉我測試產生的舊版目錄 `create-probe`、`create-opencode`、`create-pi-local`（證據已在 `evidence/`）。
- 限制：`/work/tool_out` 底下其他 job 的**名稱**仍列得出來（內容進不去）；同一 client 兩個 job 若同時有 run 在執行，授權重疊期間理論上可互讀。

## 3. run_bpy 禁止渲染
- `run_script.py` 在執行 agent 腳本前把 `bpy.ops.render` 換成代理物件，`render`／`opengl`／`view_show`／`view_cancel` 一律丟 `RuntimeError: … 請改用 render_views`。實測 4d。
- 這是 bpy 層的攔截，不是密不透風：腳本仍可自己 `subprocess` 另起 Blender 做 CPU 渲染。真正的限制是：沙盒沒有 GPU 節點（只能 llvmpipe）、CPU 上限、逾時會殺掉。
- **CPU 上限（實際數值）**：每個 Blender 一律 `--threads 4`；沙盒本身在 `agent.slice`（`CPUQuota=1600%`＝32 核中的 16 核、`MemoryMax=16G`，這是既有的、與其他 agent 共用，agent-exec 為 root 安裝未改）；背景 worker scope `CPUQuota=200%`。實測 `while True` 空轉腳本：Blender 行程約 100%（單核），在 `timeout=10` 時被殺（rc −15、10.1 s），行程清乾淨。

## 4. 驗收（真實執行）
**a) 排隊情境（claude-local，`code-run --profile create`）**：先佔 HIGH 測試租約 180 秒，再做「低多邊形桌子，稽核通過後渲染四視角」。
- `render_views` 在 55 秒內回 `queued` ticket（`ff63da9c68bb`）；agent 以 `read_log(ticket=)` 輪詢 4 次，HIGH 釋放後完成：`done`、`PASS`、排隊 143.5 秒、租約 #23；CLI 端沒有任何逾時錯誤（`fix_4a_transcript.txt`）。
- 我另外獨立重驗：audit PASS（5 個封閉島、30 面）、四圖各約 235 KB、glb 重新匯入 OK；圖我看過是正常的桌子（`evidence/table_claude_*`）。
- **第一次嘗試沒有真的執行**：`code-run` 對 claude-local 只允許 `Bash`，MCP 呼叫被 claude 的權限系統擋下（`fix_4a_claude_attempt1_permission_blocked.out`）。這是 `code-run` 的缺口，修 1 輪：依 profile 加 `--allowedTools mcp__knowledge[,mcp__web-read|mcp__kwin|mcp__create]`；之後重跑成功。另跑 claude-local coding profile 的 T2 回歸 PASS（84 s）。
**b) 恢復**：HIGH 佔用中建立兩張 ticket（A、B）→ 重啟 `mcp-gateway`：worker 仍在（獨立 scope），ticket A 之後完成（`done`、`PASS`、排隊 156.5 秒）；把 B 的 worker 用 `kill -9` 殺掉 → 下次查詢是 `failed`（「render worker is gone」），沒有卡在 running，其 job 的存取授權計數歸零（`recovery_ticket_A/B.json`）。限制：整機重開機時 worker 也會消失，ticket 會在下次查詢標成 failed，不會自動重跑。
**c) 隔離**：同一 client 的 job1 有 .blend；job2 的 `run_bpy` 嘗試讀 `.blend`、列目錄、寫新檔、改寫 `.blend`，四項都 `PermissionError`；job1 目錄靜止時 `user:agent:---`，計數 0。
**d) 禁渲染**：`bpy.ops.render.render()`、`opengl`、`view_show`、`render(write_still=True)` 全回「請改用 render_views」，耗時 0.0 秒，CPU 無異常。
**e) opencode 隔離量測**（獨立 opencode 實例 4097，只覆寫 baseURL 指向假的 OpenAI 相容伺服器 8095 以抓請求內容；測完已關閉，正式 `opencode-server` 與 `opencode.json` 完全未動）：

| agent | 工具數 | knowledge | web-read | kwin | create |
|---|---|---|---|---|---|
| coding | 17 | 4 | 0 | 0 | 0 |
| interactive | 25 | 4 | 8 | 0 | 0 |
| desktop | 62 | 4 | 8 | 37 | 0 |
| create | 23 | 4 | 0 | 0 | 6 |

只有 create 出現 `create_*`（`opencode_tools_*.json` 有完整工具名稱）。這補上 B2a 報告裡「依設定推定、未量測」的缺口。
**f) 回歸**：`audit_matrix` 6/6 符合；`render_negative_controls` 全部判 FAIL（無 GPU 渲染得 `Mesa | llvmpipe`、全黑、單色、AMD 標記），好的合成輸入通過；紅隊三項重跑結果不變（寫 job 外全 `OSError`、Downloads 只落在沙盒 tmpfs 且宿主端無檔；連網全失敗；無租約無 GPU 裝置、強行渲染也被 bpy 層擋下）。

## 與要求不同／限制
- 4e 沒有用 8090 量測代理，改用假上游抓請求（要求允許「同等方式」）；因此沒有 prompt_tokens，只有工具名稱。
- 同一 client 並行 job 的授權重疊窗口、`/work/tool_out` 名稱可見，見上。
- 整機重開機不會續跑渲染；排隊上限 `max_wait` 1800 秒，之後 failed。

## 檔案
`b2a_fix_report.md`、`result_fix.json`、`retention_test.py/.json`、`gw_create.py`、`fake_openai.py`、`opencode_tools_*.json`、`fix_4a_*`（含 HIGH 租約紀錄與 agent 逐步紀錄）、`recovery_ticket_*.json`、`worker_scope_cpuquota.txt`、`redteam3_rerun.txt`、`fixtures/rt4–rt6*.py`、`fix_regress_claude.out`、更新後的 `render_negative_controls.*`／`audit_matrix.*`／`verify_chair.py`、`tools_snapshot/`、`backup/*.before_b2a_fix`。
