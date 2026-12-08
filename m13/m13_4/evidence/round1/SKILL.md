---

## name: workstation-status description: 工作站現況、硬體分工與查即時狀態的方法 metadata: version: "1.0" source: docs/CURRENT\_STATE.md、docs/PRINCIPLES.md（2026-12-01）

# 工作站狀態

> 權限（M13-4）：查詢直接執行；刪除、覆寫、安裝、sudo 等需按鈕核准；保護資產與密鑰一律拒絕。

## 即時狀態

一律呼叫工具，不可用本文件或記憶回答「現在」的狀態：

- `ws_status`：ai-llm profile、R9700 與 RTX 5080 的使用率／VRAM／溫度／功耗、MemAvailable、swap、主要服務狀態。  
- `h3_status`：H3 渲染佇列、最近的 episode 與 clip 狀態、ComfyUI 佇列。

## 硬體分工（PRINCIPLES.md）

- R9700 專職 LLM（ai-llm，127.0.0.1:8080），不跑 3D。  
- 3D、影片、圖像在 RTX 5080（ComfyUI，127.0.0.1:8188）。

## 文件位置

- 現況：/mnt/c/ai\_projects/workstation\_ops/docs/CURRENT\_STATE.md  
- 原則：/mnt/c/ai\_projects/workstation\_ops/docs/PRINCIPLES.md