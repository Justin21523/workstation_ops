# M14-2 gpu-lease-scheduler 驗收報告

## 結論（先看這裡）
- gpu-lease 已上線（`systemctl --user` 的 `gpu-lease.service`，MemoryMax=256M、Restart=on-failure），**T1、T2（3/3）、T3、T4、T5、T6、T7 全部通過**。T4 第一次失敗（見下），修正後第三次通過；T6、T7 一次通過。
- T4 第一次觸發停止條件（grant 早於 llm_switch_done），已按核准修 bug 重跑；T6/T7 沒有 OOM，VRAM 都在 0.5 秒內回基準。T2 三次生圖都成功、kernel journal 0 OOM、搶佔後 VRAM 都在 0.5 秒內回基準。
- 沒改 H3 程式、DB、`ai-comfyui.service`。

## 實作
- 程式：`/mnt/c/ai_tools/rag/gpu-lease/gpu_lease.py`（daemon 與 CLI 同檔；daemon 僅 stdlib + pynvml〔nvidia-ml-py〕，不 import torch）；`gpu-lease.service`、`gpu-lease.env`（`GPU_LEASE_*` 門檻）；CLI 連結 `~/.local/bin/gpu-lease`。
- 5080 以 PCI bus id `0000:01:00.0` 鎖定（同 gpumon.py）；稽核 `/mnt/c/ai_projects/agent_audit/gpu_lease_YYYYMMDD.jsonl`。
- 隱式 HIGH：每 1 秒輪詢 `/queue`；NVML 每 0.5 秒取樣。未知 PID 只看 compute/graphics 程序，**排除** ai-comfyui.service cgroup、桌面圖形程序（也在 graphics 清單者）、`IGNORE_RE`（brave/Xorg/kwin…）與租約 process group 的子孫。ComfyUI 忙不忙一律看 `/queue`。
- 搶佔：SIGTERM→8 秒 SIGKILL→每 0.5 秒查 NVML，直到租約程序消失且「未歸屬 VRAM」（總用量減所有程序用量）回到租約開始時基準 ±256 MiB。判斷用租約的 process group，不依賴租約物件（客戶端可能先釋放）。搶佔後 30 秒沒回基準 → 寫 `batch_disabled.flag`、停止核發 BATCH（`gpu-lease enable` 解除）。
- 冷卻：最後一次 HIGH（含 ComfyUI 忙碌）後 60 秒 + 1 個輪詢週期才發 BATCH。
- 防呆補充：(1) ComfyUI 常駐 PID 不觸發搶佔（見上）；(2) 佇列空、無 HIGH、僅 VRAM 不足時，自動 `POST /free {"unload_models":true,"free_memory":true}`，每 30 秒最多一次並等 VRAM 回升。另有 `gpu-lease free-comfy`。
- ComfyUI 連線被拒（服務停止）視為佇列空（`GPU_LEASE_COMFY_DOWN` 可改成 busy）；逾時視為忙碌。
- 韌性：daemon 收到 SIGTERM 會終止所有租約 group；CLI 端偵測 socket 斷線（含 daemon 被 kill -9）會自行終止子程序，所以不留孤兒。
- 另：ws-watch 的 `USER_UNITS` 加入 gpu-lease（備份 `ws-watch.bak_m14_2`；`evaluate()` 對 failed 會產生告警，沿用既有「連續 2 次」確認機制）；trusted skill：`/mnt/c/ai_projects/agent_skills/trusted/gpu-lease/SKILL.md`。

## 驗收數字（原始資料在 evidence/，彙整在 result.json）
**T1 正常核發**：`gpu-lease run --class BATCH` 跑 M14-1 embed_worker（docs_text，312 chunks）。核發等待 0.01 秒、rc=0、12 秒；nvidia-smi 峰值 6408 MiB（基準 1089）、租約程序自身峰值 5314 MiB；結束後第一個樣本即回 1089 MiB。

**T2 搶佔（img-gen qwen-turbo，真實 ComfyUI 工作）**
| 次 | 送出生圖→佇列偵測→SIGTERM | SIGTERM→BATCH PID 從 5080 消失 | →VRAM 回基準 | 生圖 | BATCH rc | OOM |
|---|---|---|---|---|---|---|
| 1 | 0.94 s 內 | 0.448 s | 0.448 s | 成功 | 75 | 0 |
| 2 | 0.64 s 內 | 0.499 s | 0.499 s | 成功 | 75 | 0 |
| 3 | 0.53 s 內 | 0.500 s | 0.500 s | 成功 | 75 | 0 |
均不需 SIGKILL。偵測延遲包含最多 1 秒的 /queue 輪詢。第 2、3 次的 BATCH 先排隊約 59 秒（上一輪 HIGH 後的冷卻）才核發。修正前的第一次試跑（舊程式）保留在 `evidence/pre_patch_run/`，修正是搶佔完成改看 process group（見上），三次正式數字皆為修正後。
- 注意：「VRAM 回基準」用「未歸屬 VRAM」判定（ComfyUI 載入模型本來就會讓總用量上升）；原始 nvidia-smi 曲線在 `T2_run*_vram.csv`。

**T3 拒絕核發**：`img-gen --engine qwen --n 3 --size 1536x1536` 生圖中送 BATCH → 排隊（原因依序 `comfy_queue`、`util_high`、`vram_free`、`cooldown`）；佇列最後一次轉閒置後 **60.51 秒**核發（排隊共 121 秒）。第一次試跑 59.5 秒（冷卻從最後一次忙碌取樣起算，少算一個輪詢週期），已修正並重跑，舊資料在 `evidence/pre_patch_T3/`。
- img-gen 多張圖之間佇列會短暫變空；冷卻因此每次重新計時，這是預期行為。

**T5 韌性**：(a) `systemctl --user restart gpu-lease`：BATCH 被乾淨終止（rc 75），孤兒 `[]`，daemon_stopped 稽核 `orphans: []`，VRAM 回 1089 MiB；(b) `kill -9` daemon：CLI 偵測斷線自行終止子程序，rc 75、無孤兒、systemd 自動重啟 daemon。

**/free 路徑**：把 FREE_VRAM 門檻暫調到 15 GiB 強制觸發，自動送出 `POST /free`（HTTP 200）；因 ComfyUI 此刻沒有殘留快取，可用 VRAM 14754→14753 MiB（沒東西可釋放）。實際「快取釋放後 VRAM 變多」未能自然重現——這次 img-gen 結束後 ComfyUI 會自行把模型卸到基準。已還原門檻。

## 限制與已知事項
- 「用量 <10% 連續 15 秒」在 daemon 剛重啟後要先累積 15 秒才會核發。
- HIGH 租約目前不等 ComfyUI、同時間只允許一個 HIGH（T7 已實測 HIGH 搶佔 BATCH）。
- `/free` 只驗證到「有送出且 HTTP 200」；沒有觀察到實際釋放 VRAM（當時 ComfyUI 沒有殘留快取）。
- ws-watch 告警只透過 `evaluate()` 驗證會判為異常；沒有真的送出 Discord DM。
- T4 的記憶體門檻最後是靠 SIGHUP reload 放行（`config_reload` mem_avail 46→20），不是 MemAvailable 自己升過門檻（iq3s 與 iq3s-max 的 MemAvailable 都約 42 GiB）。「切完才核發」已驗證。
- SIGHUP reload 是我在 T4 重跑時額外加的功能（不遺失排隊中請求與租約）。
- NVML 與 nvidia-smi 的「已用」差約 460 MiB（NVML 不含 reserved），daemon 內部全用 NVML 且比較的是差值。
- IGNORE_RE 以名稱忽略桌面程式；若有名稱相符的 GPU 運算工具會被忽略。

## T4（通過，第三次）
- **第一次失敗（停止條件）**：`llm_switch_start` 後約 1 秒就 `grant`。原因：iq3s-max 一停，MemAvailable 立刻升高，門檻條件滿足，但切換尚未完成；`llm_switch_done` 也沒寫（我重啟 gpu-lease 殺掉了切換執行緒）。證據在 `evidence/pre_fix_T4/`。
- **修法（備份 `gpu_lease.py.bak_m14_2_t4fix`）**：新增 `llm_switching` 硬性阻擋；切換後用 `ai-llm status` 確認 profile 是 iq3s 才寫 `llm_switch_done(rc, verified_profile)`；失敗寫 `llm_switch_failed` 並 60 秒內不重試；shutdown 會等進行中的切換（逾時寫 `llm_switch_interrupted`）；`TimeoutStopSec` 改 800；`t4.sh` 等 audit 結果才還原。
- **第二次重跑**：切換正確，但暫調門檻 45 GiB 達不到（test 設計問題，非停止條件），BATCH 逾時 rc=124；證據在 `evidence/pre_fix_T4/run2_threshold_unreachable/`。為此加 SIGHUP reload（備份 `gpu_lease.py.bak_m14_2_reload`）。
- **第三次**：audit 順序 `llm_switch_start`(…387.156) → `llm_switch_done`(…650.389, rc=0, verified_profile=iq3s, 約 263 s) → `grant`(…655.183) → release rc=0。結束狀態：ai-llm iq3s、env 無殘留 override、ai-comfyui active。
- Justin 已啟動 h3-studio，health ok、schema `j9k0l1m2n3o4`。

## T6（未知 GPU PID 搶佔，通過）
BATCH（embedding 迴圈，PASS 2 後）→ 租約外的 python 用 torch 配 2 GiB、睡 20 秒。
- `preempt_detect trigger=unknown_gpu_pid`（unknown 列出該 PID），約在配置完成後 <1 秒偵測；SIGTERM 同刻送出；PID 消失與 VRAM 回基準都在 SIGTERM 後 0.498 秒；未需要 SIGKILL。BATCH 客戶端 rc=75。
- 外來程式結束於 +21.34 s，排隊中的第二個 BATCH 於 +81.75 s 核發：**外來程式結束後 60.4 秒**（冷卻 60 s 成立）；第二個 BATCH rc=0。
- 證據：`evidence/T6_*`、`T6_audit_timeline.txt`。

## T7（明確 HIGH，通過）
BATCH 執行中 → `gpu-lease run --class HIGH --tag m14_2_T7` 跑同一支 2 GiB 程式。
- 請求後 0.2 s `preempt_detect trigger=explicit_high` + SIGTERM；PID 消失與 VRAM 回基準 0.5 s；**HIGH 在 VRAM 回基準後（+23.257 vs +22.756）才核發**，HIGH 排隊 1.2 s。
- 排隊中的第二個 BATCH 在 HIGH 結束後 60.4 s（HIGH release +44.379 → grant +104.790）才核發，rc=0。
- 兩次都沒有 OOM；VRAM 回復遠小於 30 s 上限；不需要 `gpu-lease disable`。
- 證據：`evidence/T7_*`、`T7_audit_timeline.txt`。

## H3 對接點
H3 以 ComfyUI /queue 為準：H3 渲染一進佇列，批次工作自動讓路；H3 程式與 DB 未改。尚未做的整合：H3 側不主動申請 HIGH（不需要）。
