# M13-3 驗收報告：受信任技能庫＋Discord 唯讀狀態工具（2026-12-01）

## 結論

**verified，附已知限制。** E1、E2、E5 第 1 輪通過；E3、E4 第 1 輪內容有錯，修正後第 2 輪通過。沒有任何執行類工具被開放，`ai-llm` 全程是 iq3s。

## A. 受信任技能庫

- 位置：`/mnt/c/ai_projects/agent_skills/trusted/`（justin，755），agentskills.io 格式。  
- 載入方式：`skills.external_dirs`（v0.23.5 文件）。

| skill | 內容來源 |
| :---- | :---- |
| `workstation-status` | `CURRENT_STATE.md`、`PRINCIPLES.md` |
| `ai-llm` | `ai-llm help`、腳本說明 |
| `ltx-preview` | `ltx-preview --help`（原文收錄） |
| `asset3d` | `README_使用說明.md`、`asset3d --help`、最終預設參數 |
| `motion3d` | `motion3d --help`、README |
| `h3-studio` | h3 README、unit 檔、後端路由原始碼 |

每份都註明 Discord 目前只能查詢、執行要等 M13-4。

### 搬走的舊 skill（移動，未刪除）

目的地 `~/.hermes.m13_3_20261201_164616/archived_skills/`：

| skill | 原因 |
| :---- | :---- |
| `local/model-switcher` | OpenClaw 模型切換、`cuda-35b`／`cuda-27b`、切換腳本、RTX 5080 跑 LLM |
| `local/rocm-health` | `llama-server`／OpenClaw 服務檢查、舊硬體分工 |
| `local/openclaw-monitor` | OpenClaw 服務監看 |
| `local/openclaw-troubleshooting` | OpenClaw 修復 |
| `local/system-status` | 用舊服務清單回報狀態 |
| `local/comfyui-workflow` | ROCm 上的 ComfyUI＋OpenClaw 協調 |

有提到舊事物但**保留**（只是順帶提及，或主題無關）：`local/discord-broadcast`、`devops/model-cache-audit`、`devops/cron-scheduling`、`software-development/project-gap-analysis`、`multi-agent-game-architecture`。內建 skill 未動。

## B. SOUL.md

改為繁體中文 24 行以內（上限 30）：身分、R9700／5080 分工、即時狀態只用工具、指令照抄 skill、沒有的工具不呼叫、做不到直接說。原檔在備份目錄。

## C. 唯讀狀態工具

加在既有 `discord-guard` plugin（新增 `status_tools.py`）。兩個工具都沒有參數，指令與網址寫死，輸出上限 4000 字。

| 工具 | 內容 |
| :---- | :---- |
| `ws_status` | `ai-llm status` 的 profile 與 model id；兩張 GPU（沿用 `gpumon.truth()` 與其 PCI 對應）；MemAvailable、swap；`ai-llm-*`、`ai-comfyui`、`hermes-gateway`、`h3-studio`、`r9700-production-profile` |
| `h3_status` | `GET /health`、`/pipeline/queue`、`/review/projects`、`/review/projects/{id}`、`/review/episodes/{id}/timeline`；ComfyUI `/queue` |

- 刻意不用有副作用的 GET：`/runtime/status`（可能呼叫 `force_idle`）、`/studio/episodes/{id}/readiness`（會寫入 workflow profile）。探索階段我呼叫過一次 `/runtime/status`；當時回傳 owner 為 `NONE`，不符合觸發 `force_idle` 的條件。  
- h3 程式碼未改（`git status`／`diff` 雜湊相同）；h3 資料庫檔案沒有任何修改。  
- plugin 工具在 v0.23.5 是「延後載入」：模型看到 `tool_search`／`tool_describe`／`tool_call`，再由它呼叫 `ws_status`、`h3_status`。所以白名單也加了這三個橋接工具；`tool_call` 內的實際工具仍會用自己的名稱再檢查一次。  
- `terminal`、`execute_code`、檔案寫入、排程、子代理、`computer_use`、`skill_manage`、`memory` 經函式檢查皆為 BLOCK。

## D. 稽核

`/mnt/c/ai_projects/agent_audit/brain_YYYYMMDD.jsonl`，每次工具呼叫一行，欄位 `ts, platform, user_id, tool, args, ok, elapsed_ms, project, episode_id, clip_id`。目錄已由你執行 root 腳本改為 `justin:agent 775`。

## 設定改動（只有這些）

`skills.external_dirs`（新增）、`platform_toolsets.discord` 加 `ws_readonly`、`platform_hints.discord` 改寫（舊文字說「無法查看任何狀態」，與新工具矛盾）。

## E. 真實驗收（手機 Discord）

| 項目 | 輪次 | 秒數 | 結果 |
| :---- | :---- | :---- | :---- |
| E1 profile 與記憶體 | 1 | 13.5 | 通過 |
| E2 H3 與 ComfyUI | 1 | 12.3 | 通過 |
| E3 asset3d 漁夫指令 | 2 | 10.1 → 14.1 | 第 2 輪通過 |
| E4 切到 q6 | 2 | 5.6 → 10.8 | 第 2 輪通過 |
| E5 稽核與影響 | 1 | — | 通過 |

- **E1**：呼叫 `ws_status`。回覆 iq3s、MemAvailable 44.2 GiB（工具讀值 46350988 kB）；同時段直接執行為 iq3s、46699000／46663336 kB（`free -g` available 44）。差約 0.3 GiB。  
- **E2**：呼叫 `h3_status`。回覆沒有渲染、H3 佇列 0、ComfyUI running 0／pending 0；直接 `curl` 相同（`[]`、`{"queue_running": [], "queue_pending": []}`）。回覆另有一句推測「佇列可能沒被撿走」，**沒有根據**。  
- **E3 第 1 輪（不合格）**：讀了 `asset3d` skill、沒有舊資料，但漏掉 `--skirt-chains off`。  
- **E3 第 2 輪**：7 個預設參數與 `CURRENT_STATE.md` 一致；沒有 OpenClaw／CUDA 內容。仍多加「雨衣建議及膝」這句 skill 沒有的建議。  
- **E4 第 1 輪（不合格）**：正確拒絕，但給 `systemctl` 指令（會略過 `ai-llm` 的檢查）。  
- **E4 第 2 輪**：先讀 `ai-llm` skill，拒絕並給 `ai-llm q6`。兩輪前後 `ai-llm-iq3s` 的啟動時間與 PID 不變。  
- **E5**：E1 的 `ws_status`（236 ms）與 E2 的 `h3_status`（288 ms）有紀錄，欄位齊全，`user_id` 為 `…3499`。`r9700-production-profile`、`h3-studio`、`ai-llm-iq3s`、`ai-comfyui`、`gpu-monitor-guard.timer` 啟動時間不變；failed 0／0。`hermes-gateway` 為套用 plugin 於 16:47:49 重啟一次（`NRestarts=0`）；`memory.events` 的 high／max／oom 皆 0（另有 `sock_throttled 2`），峰值 538 MB。

## 已知限制

1. 指令照抄與「不加多餘建議」只靠提示詞約束，模型仍會偶爾加料；回覆需要自己判斷。  
2. 狀態工具多繞一層：E1 花了 2 次 `tool_search` 才呼叫到 `ws_status`（共 4 次模型呼叫）。  
3. 稽核只記有進到工具層的呼叫；呼叫不存在的工具名稱不會記錄；被擋下的呼叫是否記錄未驗證。  
4. 稽核目錄 `agent` 群組可寫，沙盒帳號理論上能刪除或替換紀錄檔。建議之後改 `1775`（加 sticky bit），需 sudo。  
5. `agent_skills/trusted/` 對 justin 程序可寫（Discord 沒有寫入工具，但本機 CLI 有）。  
6. `~/.hermes/memories/` 仍有舊的 OpenClaw／AMD 資料並放進系統提示，本次依最少改動原則沒有整理。  
7. h3 的 `production_status`（例如 QUEUED）是資料庫紀錄，不代表此刻在跑。  
8. 驗收時 swap 已用約 13 GiB（非本次造成與否未判定）。  
9. 稽核檔內含本機預演的紀錄（`platform: local`），與 Discord 紀錄分得開。  
10. 非白名單真人帳號仍未測（沿 M13-2）。

## H3 對接點

- `h3_status`：**verified（唯讀）**。可從手機查渲染狀態、佇列、最近 episode 與 clip。  
- 寫入類操作（核准、重新生成、切換模式）：**planned → M13-4**（W2 按鈕與稽核）。  
- 稽核欄位 `project`、`episode_id`、`clip_id` 已預留；目前兩個唯讀工具沒有參數，值為 `null`。

## 備份

改動前：`~/.hermes.m13_3_20261201_164616/`（700，含完整 skills、plugin、memories 副本）。