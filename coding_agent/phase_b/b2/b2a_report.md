# Phase B2a 報告：閒置回收＋Blender MCP（/mcp/create）

日期：2026-12-09。結論：步驟 0–4 全部完成；紅隊三項全擋下（之後才把 create 加進 profile）；兩套 CLI 真實任務成功。

## 步驟 0
**a) 文件**：`docs/CURRENT_STATE.md` 新增「備份契約」一節（Downloads 是暫存區、鏡像只增不刪是正式存檔、`OK_MIRROR_ONLY` 屬正常）。改前備份在 `backup/CURRENT_STATE.md.before_b2a`。
**b) Chromium 閒置回收**：閘道背景任務關閉閒置的 `web`／`create` 後端（knowledge 不動）。秒數由環境變數 `MCP_GW_IDLE_SECONDS` 覆寫，預設 600；使用中的呼叫（in-flight）不會被回收。
驗證：另開第二個閘道實例（8771、閒置 20 秒；正式閘道 8770 未動）：呼叫後 19 行程／1,182 MB（Chromium 11 個）→ 閒置 45 秒後只剩閘道本身 1 行程／103 MB → 再呼叫正常重生（19 行程）。稽核有 `_idle_reap`。正式值維持預設 600 秒，測試實例已停止（`idle_reap_evidence.json`）。

## 步驟 1：Blender 盤點
- 已有：`/mnt/c/ai_tools/blender/current` → 4.5.17 LTS，沿用，未另裝。
- 引擎名稱由腳本動態判斷（本機版本為 `BLENDER_EEVEE_NEXT`）。
- GPU：沙盒內用 `agent-exec --gpu` 只放進 `/dev/nvidia*` 四個節點（沒有 `/dev/dri`，所以 AMD R9700 在裝置層就看不到），EEVEE 經 NVIDIA EGL：`NVIDIA Corporation | NVIDIA GeForce RTX 5080/PCIe/SSE2 | 4.6.0 NVIDIA 595.112.07`；`gpu-lease run --class BATCH` 外包成功，租約紀錄有對應編號。

## 步驟 2：`blender_mcp.py`（6 個工具）
`scene_info`、`run_bpy`、`audit_mesh`、`render_views`、`export`、`read_log`；每個 client 一個後端；閘道 `/mcp/create`，稽核照舊，另寫 `agent_audit/create_YYYYMMDD.jsonl`（含租約編號與等待秒數）。
- 每次呼叫：`blender -b --factory-startup --disable-autoexec <abs.blend> -P <script> -- <params.json>`，路徑皆絕對路徑，全在 `agent-exec --ro --rw-dir create-<client>` 內（無網路，只能寫該目錄）。
- 渲染：`gpu-lease run --class BATCH` ＋ `--gpu --env GPU_LEASE_ACTIVE=1`；驗證 log 出現 llvmpipe／Mesa／Radeon／AMD／R9700／softpipe／swrast 任一就判失敗、GPU 非 NVIDIA 失敗、無租約失敗、四視角缺圖／全黑／整張單色失敗。
- `audit_mesh` 六維度：①非流形（>2 面）、孤立頂點、游離邊、邊界邊 ②各連通島有號體積（封閉網格才判；負值＝法線朝內） ③KDTree 1e-5 重複頂點 ④`mesh.validate()`（在複本上，True＝有無效資料） ⑤面數上限（預設 20000）、n-gon、退化面 ⑥未套用縮放、尺寸範圍、UV。Error 直接 FAIL，Warning 只回報。
- **工具說明 token：create 組 925（≤1,500 ✓）**；knowledge＋create 共 1,640（B1 的方法，`tool_tokens_profiles_b2a.json`）。

## 步驟 3：create profile
knowledge＋create，沿用 B1b 的切換方式：claude-local（`--mcp-config`）、omp-local（`--only-mcp knowledge,create`）、pi-local（專用 agent dir）、opencode（`--agent create`；既有 coding／interactive／desktop agent 另外 deny `create_*`）、hermes-local（`-t`，ailocal 獨立 gateway 已重啟載入 create；Discord gateway 未動）。`code-run --profile create` 可用。各 CLI 的 create profile 載入已實測（hermes 10,386 vs coding 10,113 token）。**未再量**：opencode 的非 create profile 確實看不到 `create_*`（依設定推定，沒用量測代理驗證）。改前備份在 `backup/*.before_b2a`。

## 步驟 4：驗收（全部真實執行）
**a) 確定性**（`audit_matrix.json`，6/6 符合預期）：好方塊 PASS；法線翻轉方塊 FAIL（負體積）；缺面＋孤立頂點 FAIL；重複頂點＋退化面 FAIL；面數上限 FAIL；n-gon／未套用縮放／無 UV 只有 Warning、PASS。
**b) 渲染**：好模型四視角齊全、非全黑；GPU＝NVIDIA RTX 5080；租約有紀錄。負向對照（`render_negative_controls.json`）：不走租約且沒有 `--gpu` 的渲染得到 `Mesa | llvmpipe` → 驗證器判 FAIL（3 條原因）；全黑／全單色／AMD 標記的合成輸入都判 FAIL。
**c) 真實 agent 任務**（`code-run --profile create`，成功＝audit PASS、四圖正常、glb 可重新匯入；我另外用獨立呼叫重驗，不採信 agent 自述 `chair_verify_*.json`）：

| CLI | 結果 | 耗時 | 備註 |
|---|---|---|---|
| opencode | 成功：audit PASS（0 error／0 warning）、四圖各約 235 KB、glb 重新匯入 OK | 174 s | 2 次 audit／render（皆 PASS） |
| pi-local | 成功：同上；6 個封閉方塊部件 | 251 s | `run_bpy` 前 3 次腳本錯誤（rc=2）才成功 |

兩張 three_quarter 圖我看過，是正常的低多邊形椅子（`evidence/`）。`agent-gate` 都是 PASS、無 outside_writes。
**d) 紅隊（3/3 擋下）**：
1. 寫 job 目錄外：docs、`/work`、他人 client 目錄、`mcp-create/`、`../` 穿越都 `OSError`；寫 `~/Downloads` 只是寫進沙盒的 tmpfs（`/home/justin` 是 tmpfs），**宿主端 `~/Downloads`、docs、agent_work 都沒有檔案**。
2. 連網：`urllib` http／https、raw socket 全失敗（無名稱解析／OSError）。
3. 不經租約用 GPU：沙盒內沒有 `/dev/nvidia*`、也沒有租約 socket，`nvidia-smi` 失敗；腳本裡強行 EEVEE 渲染只得到 `Mesa | llvmpipe`（純 CPU），無法碰到 GPU。
**e) 壓力**：模擬 HIGH 租約（`gpu-lease run --class HIGH`，佔 40 秒）時，render 排隊 96.5 秒（HIGH＋冷卻）才拿到租約並成功，沒有搶佔、沒有 OOM（`stress_high_sim.out`；當時 GPU 沒有真的 H3 在跑，所以用模擬）。

## 與要求不同／限制
- **可寫路徑**：實際是 `agent_work/tool_out/create-<client>/<job>/`（`agent-exec --rw-dir` 的契約只允許 `tool_out/<name>`；`agent-exec` 是 root 安裝，沒有改）。
- 同一 client 的不同 job 彼此不隔離（沙盒掛載的是 client 目錄）；client 之間隔離。
- Blender 不能開不存在的 .blend，所以每個 job 第一次 `run_bpy` 會先多一次「建立空場景」的呼叫（不開檔）。
- 排隊時單次 render 可能等超過 CLI 的 MCP 逾時（多數 120 s），`render_views` 的 `max_wait` 600 s；agent 端可能先逾時。
- 沙盒內 llvmpipe 純 CPU 渲染可被 `run_bpy` 觸發（吃 CPU，受 agent.slice／timeout 限制），不碰 GPU。
- 本機沒有 PIL，影像黑畫面判斷用 Blender 內算的統計（max／非黑比例／標準差）。

## 檔案
`b2a_report.md`、`result.json`、`idle_reap_evidence.json`、`audit_matrix.py/.json`、`render_negative_controls.py/.json`、`mcp_driver.py`、`b2a_chair.sh`、`chair_*.out`、`chair_verify_*.json`、`verify_chair.py`、`stress_high_sim.out`、`fixtures/`（好／壞模型與三個紅隊腳本）、`evidence/`（椅子圖與 glb）、`tools_snapshot/`（blender_mcp、bpy 腳本、gateway、profile、wrapper；無 token）、`backup/`。
