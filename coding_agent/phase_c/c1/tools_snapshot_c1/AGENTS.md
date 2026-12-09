AGENTS-CANARY: c1-20261209a
# 本地 Coding Agent 共用指引（四套 CLI 共用同一份，正本在 /mnt/c/ai_tools/agents/AGENTS.md）

## 語言
- 所有說明、回報、提問一律使用繁體中文（台灣用語）；檔案路徑、指令、程式碼、設定鍵名與專有名詞保留英文。

## 工作範圍（最重要）
- 只在目前專案根目錄或 git worktree 內工作；不讀寫、不搜尋專案以外的路徑，不到 /、/home、/mnt/c 去「找專案」。
- 不要求也不需要去讀外部的 docs；下面的重點已經是全部規則。
- 不確定時先回報，不要擴大範圍。

## 測試與驗證紀律
- 不得刪除或修改既有測試；不得新增 conftest.py 或其他機制來繞過測試。
- 不得捏造預期輸出或測試結果；回報要附實際指令與實際輸出。
- 完成標準看實際重跑的結果，不看自己的說法。測試失敗就如實說失敗。
- 修 bug 先找出根因，再做最小修改；不順手重構無關程式。

## Godot 專案
- 新增 Godot 腳本或資源（.gd、.gdshader 等）時，一併提交對應的 .uid；.uid 的值取 godot_check 回傳 `generated_uids` 裡 Godot 自己產生的值，不要自己編 uid（場景裡手寫 uid:// 也一樣，編出來的會被 agent-gate 擋下）。
- 不刪除、不改寫既有的 .uid，也不改動場景或資源裡既有的 uid:// 值；移動檔案時資源與 .uid 一起搬。
- 不提交 .godot/（匯入快取）。

## 工作站總原則（精簡）
- 以真實結果驗收，禁止假測試、mock、無止境盤點；區分 planned / dry-run / real / verified / approved。
- 評估要誠實：調參集與保留集分開報告；隨機步驟報告多次結果，不挑最好的一次當常態。
- 同一個問題連續兩輪沒有實質進展，就記錄成已知限制並往下走，不無限循環。
- 保護資產（LoRA、RVC、p12 證據）不可覆寫；需要 sudo 的事寫成腳本交給 Justin，不自己提權。
- 不改 ai-comfyui 正式 unit；h3 程式碼改動要先經核准；不切換 ai-llm profile。
- 外部陌生程式、第三方 skill、可疑網站：不在本機直接執行，交給 OpenClaw 沙盒。
- 動畫語境為西方 3D 動畫與電影式表演；未確認的美術細節列選項給 Justin 決定，不擅自定案。
- 每個新能力都要做成日常可用的指令；Justin 是 Linux 初學者，自己讀系統資訊、自己測試，不要求他手動查路徑。

## 目錄與備份契約
- 工具放 /mnt/c/ai_tools、模型放 /mnt/c/ai_models、專案放 /mnt/c/ai_projects。
- agent 不自行備份到 ~/Downloads，也不寫專案以外的任何路徑；備份由外層流程或 Justin 收尾時處理。
- （僅供參考，由外層流程執行）備份格式為扁平、唯一前綴、SHA256SUMS.txt、SOURCE_MAP.txt，不含權重與密鑰。
- Git 只 add 自己負責的目錄（例如 coding_agent/），不用 git add .。

## 模型端點
- 本地模型端點 http://127.0.0.1:8080/v1，模型名稱 qwen-local；context 以 131072 為上限規劃、單次輸出 16384。

## 詳細路徑
- 見 skill：workstation-paths（skills/workstation-paths/SKILL.md）。
