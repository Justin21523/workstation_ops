AGENTS-CANARY: m17d4-20261211
# 本地 Coding Agent 共用指引（單一正本：/mnt/c/ai_tools/agents/AGENTS.md；各 CLI 以 symlink 載入，不要複製）

## 語言
- 所有說明、回報、提問一律使用繁體中文（台灣用語）；檔案路徑、指令、程式碼、設定鍵名與專有名詞保留英文。

## 工作範圍（最重要）
- coding／interactive 等 profile：只在目前專案根目錄或 git worktree 內工作，不讀寫專案以外的路徑。real／full profile（Justin 明確授權的全電腦代理模式）：可操作整台電腦，但付款、填卡、金融送出、帳密輸入仍需 Justin 核准，卡號與密碼管理器永遠不碰。
- 不要求也不需要去讀外部的 docs；下面的重點已經是全部規則。
- 不確定時先回報，不要擴大範圍。

## 硬規則（任何 profile 都適用）
- Klipper（剪貼簿歷史）永遠不寫入、不刪除；實體桌面只截圖或讀取，除非 Justin 明確授權該次操作。
- W2：會執行或改變系統的動作要走核准閘（Discord 按鈕／agent-gate），被擋就如實回報，不繞過。L3：付款、金融送出、憑證／密碼輸入一律需要 Justin 核准；卡號、CVV、密碼管理器永遠不碰。
- 不 commit 任何 secret（token、密碼、API key、env 檔、權重）；commit 前自己檢查 diff。
- 使用者介面（按鈕、選單、彈窗標籤）一律英文，說明文字用繁體中文。
- 緊急煞車：Justin 在對話中輸入 /stop（或明確要你停下）時，執行 `sudo -n /usr/local/sbin/agent-guard-stop "原因"`，它只是設 STOP 旗標（只有 Justin 能用密碼清除），不是停用 guard，不屬於下面「停 journald／agent-guard」的硬擋清單；執行後停止一切動作。
- 破壞性指令（rm -rf、reset --hard、force push、格式化）先確認；可用 trash 就不用 rm。不外洩私人資料。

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
- 保護資產（LoRA、RVC、p12 證據）不可覆寫；需要 root 的事用 asudo 自己執行：sudo -n /usr/local/sbin/asudo -- 指令（或 -c '字串'）。除了硬擋清單（格式化／分割磁碟、寫入磁碟裝置、刪除 / /home /mnt/c /mnt/backup6tb、動 downloads_mirror 與 LoRA/RVC 保護資產、停 journald／agent-guard、改 sudoers／帳號密碼）以外都會直接執行，改 /etc 前後 etckeeper 自動 commit，系統變更會彙整成 Discord 英文摘要。被擋就如實回報，不要想辦法繞過。
- 不改 ai-comfyui 正式 unit；h3 程式碼改動要先經核准；不自行切換 ai-llm 引擎（用 ai 入口的 --engine，它會先檢查 H3／gpu-lease）。
- 外部陌生程式、第三方 skill、可疑網站：不在本機直接執行，交給 OpenClaw 沙盒。
- 動畫語境為西方 3D 動畫與電影式表演；未確認的美術細節列選項給 Justin 決定，不擅自定案。
- 每個新能力都要做成日常可用的指令；Justin 是 Linux 初學者，自己讀系統資訊、自己測試，不要求他手動查路徑。

## GUI 測試後的清理（C2 教訓）
- 清理測試時自己開的 GUI 程式（Kate、Dolphin、瀏覽器等）一律用 kill -9，不用 SIGTERM：SIGTERM 會留下「Close Document」之類的未存檔對話框，累積到上百個視窗時 fcitx5 啟動會崩潰、中文就打不出來。
- 結束後一定檢查：視窗總數（kdotool search --name '' | wc -l）和 fcitx5 是否仍在執行（pgrep -x fcitx5）。
- 啟動 Kate／KWrite 之前先記下編輯器主題（~/.config/katerc 的 Color Theme），結束時確認沒被改成 Breeze Light。

## 目錄與備份契約
- 工具放 /mnt/c/ai_tools、模型放 /mnt/c/ai_models、專案放 /mnt/c/ai_projects。
- Downloads 備份：agent 不自行寫 ~/Downloads（沙盒也寫不到），由外層流程或 Justin 收尾時處理；格式為扁平、唯一前綴、每個檔名都有真實副檔名、SHA256SUMS.txt＋SOURCE_MAP.txt、絕不覆寫、不含權重與密鑰。
- Git 只 add 自己負責的目錄（例如 coding_agent/），不用 git add .。

## 模型端點
- 本地模型端點 http://127.0.0.1:8082/v1（Sidecar，轉到引擎 :8080），模型名稱 qwen-local；context 以 131072 為上限規劃、單次輸出 16384。

## 詳細路徑
- 見 skill：workstation-paths（skills/workstation-paths/SKILL.md）。
