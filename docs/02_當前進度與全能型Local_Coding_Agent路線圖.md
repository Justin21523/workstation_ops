# 02｜工作站當前進度與「全能型 Local Coding Agent」建置路線圖

## 一、已完成並結案之底座里程碑（截至 2026-12-08）
- **硬體底座與統一 LLM 引擎（M1–M3 / 4-0）**：雙卡滿載併存零 OOM、模型倉庫單一來源契約落地、四套 CLI 前端（`claude-local`、`pi-local`、`hermes-local`、`opencode`）接入。
- **多模態影音與 3D 第一階段（4-A / 4-B / M11–M12d）**：ComfyUI `cu130` 升級與主力模型就緒；`asset3d` 與 `motion3d` 上線（五層交付分級，高階物理布料留待 RTX 3090）。
- **H3 Studio 核心管線穩定化（H3-0 ～ H3-3c 結案）**：完成 E2E-3 6 分 34 秒長片實拍（95 支 Clip、CER 0.0018、A/V 誤差 +0.341 ms）與 Discord 通知外洩防護補丁；後續深度重構已轉入獨立「子專案 A」。
- **雙引擎自主大腦 v0（M13 結案）**：Hermes Agent（受信任總控、Discord 閘道、W2 按鈕核准、6+1 自動化排程）＋ OpenClaw（`bwrap` 隔離沙盒）。
- **統一多模態 RAG 與中央 GPU 排程（M14 結案）**：嵌入式 LanceDB（`float16[1024]` + 原生 FTS + `Reranker-2B`，`hit@5` 0.946）、`gpu-lease` 三級租約（`HIGH`/`INTERACTIVE`/`BATCH`，0.5 秒搶佔讓路）、`ai-inbox` 全模態入庫（含 WhisperX + 聲紋實名化與 6TB 只增不刪鏡像）、`rag-mcp` 四工具接入 Hermes（`rag_first` 強制優先檢索）與 H3 共用 QC 硬性關卡。
- **自造工具工廠（M15 結案）**：七步閉環工廠（含自動生成負向反例測試與靜態安全掃描），已由本地 Qwen 模型親自造出並上線 `backup-audit v3` 與 `clip-tag`。

## 二、當前第一優先主線：打造「全能型 Local Coding Agent」
為落實「第二層日常開發與自動化優先交由本地 Agent 執行」的最高原則，現階段優先建置具備雙介面同步、跨領域 MCP 與雙軌桌面操控的本地主力代理系統：

### 分階段建置路線圖（Phase A ～ Phase E）
- **Phase A（雙介面 Coding 核心與驗證閘門）**：建置常駐 Client-Server Coding Harness（CLI + 瀏覽器 Web UI 即時同步），結合 oh-my-pi / OpenCode 優勢，強制注入自動化驗證閘門（LSP 診斷 + `pytest` 必過）與「連續卡關 3 次自動產出 `ESCALATION_HANDOFF.md` 交棒包」機制。
- **Phase B（跨領域創作 MCP 工具鏈）**：串接 **Blender MCP**（3D 建模、面數/法線檢核、EEVEE 渲染視覺回傳）、**Godot MCP**（場景與 GDScript 開發、無頭執行與截圖擷取）、`pw-mcp-gated` 與 `rag-mcp`。
- **Phase C（雙軌桌面操控與安全閘門）**：打通軌道 A「隔離虛擬桌面（`kwin_wayland --virtual` / `Xvfb`）不搶鍵鼠操作」與軌道 B「KDE Wayland 實體鍵鼠接管（`computer-use-linux` + KDE 剪貼簿中文輸入 + 人工核准閘門）」。
- **Phase D（L1–L5 達標基準測試）**：執行五大維度硬性 Pass/Fail 實戰驗收（L1 多檔程式重構、L2 3D 與遊戲開發、L3 影音管線自動化、L4 雙軌桌面操控、L5 雙介面同步與容錯壓力測試）。
- **Phase E（正式上線與後續主線接續）**：轉為工作站第二層標準主力執行器，開放無限子專案（Spokes）並聯開發，並依序推進剩餘底座任務（`4-C` Elio 即時語音 → `4-E` 三卡 RTX 3090 → `Graphiti` 時間記憶圖譜 → `M16` 無審查模型盲評）。
