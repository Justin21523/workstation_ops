---
name: ai-llm
description: R9700 本機 LLM 的 profile 清單與切換指令（只供查詢）
metadata:
  version: "1.0"
  source: ai-llm help、ai-llm 腳本說明（量測日期 2026-11-23）
---
# ai-llm

> 目前 Discord 只能查詢；切換、停止等操作要等 M13-4，現在只能請 Justin 自己在終端機執行。

R9700，127.0.0.1:8080，model id 一律是 `qwen-local`。

## 指令
```
ai-llm {q6|fast|iq3s|iq3s-max|fast-mx|cydonia|status|stop|restore|help|bench [label]}
```
- `ai-llm status`：目前 profile、/v1/models、R9700 VRAM、free -g。
- `ai-llm stop`：停止所有 profile。
- 現在是哪個 profile：呼叫 `ws_status`，不可用本文件推測。

## Profile
| profile | context | 用途（ai-llm help） |
|---|---|---|
| q6 | 128K | 複雜專案、最難的除錯、3D（Blender/three.js）；慢 |
| fast | 200K | 日常快速寫碼（預設 fast） |
| fast-mx | 200K | 最快；Blender 5 API 較弱，回答偏簡體中文 |
| iq3s | 256K | 長文件／整個程式庫，可與 H3、ComfyUI 併存 |
| iq3s-max | 256K | 獨占：H3 與 ComfyUI 必須先停 |
| cydonia | 64K | 創意寫作、圖像提示詞擴寫；不適合結構化規劃 |
