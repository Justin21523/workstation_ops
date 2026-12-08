# 工作站總原則摘要（完整版在 claude.ai 專案《專案總目標與定案架構紀錄》）

- 以真實結果驗收，禁止假測試、mock、無止境盤點；區分 planned / dry-run / real / verified / approved。  
- 評估要誠實：調參集和保留集分開報告；隨機步驟要報告多次結果，不挑最好的一次冒充常態。  
- 3D 交付分層：preview / mesh / textured / rigged\_animated / game\_ready，report.json 的 delivery\_tier 只能標到實際驗證過的層。  
- 非商用元件要列進 report.json 的 noncommercial\_components。  
- 動畫語境：西方 3D 動畫與電影式表演（Pixar 為參照），排除日系動漫風格與術語；未確認的美術細節（材質、比例、色彩、燈光、鏡頭）列選項給 Justin 決定，不擅自定案。  
- 前情真實性：AI 提案、dry-run、已否決草案不可當成已發生的正式前情。  
- 3D 品質：在本機盡量接近 Tripo 等級，不付費比較；各種開源方法都要實測，每種能力最後只留 1–2 個最好的，落選的封存到 /mnt/backup6tb 後刪除。  
- 目錄：工具 /mnt/c/ai\_tools、模型 /mnt/c/ai\_models、專案 /mnt/c/ai\_projects；新增或修改的檔案扁平備份到 \~/Downloads（唯一前綴、SHA256SUMS、SOURCE\_MAP、正確副檔名，不含權重和 token）。  
- 保護資產（LoRA、RVC、p12 證據）不可覆寫；sudo 寫成腳本交給 Justin；不改 ai-comfyui 正式 unit；h3 程式碼改動要先經核准。  
- R9700 專職 LLM（ai-llm 8080），不跑 3D；3D、影片、圖像在 RTX 5080。  
- 每個新能力都要做成日常可用的指令。新能力同步註冊成 slash 或快捷指令。Justin 是 Linux 初學者：自己讀系統資訊、自己測試，不要求他手動查路徑或拼接指令。回覆用繁體中文（台灣），技術名詞保留英文。

## 停損原則

- 同一個問題連續兩輪沒有實質進展，就記錄成已知限制並往下走，不無限循環。

## 里程碑與定案原則

- M13 之後每個底座里程碑的驗收報告都要有「H3 對接點」一節。  
- 重大定案同步更新 CURRENT\_STATE.md。  
- Bot 與服務設定以最少改動達成功能為原則，不整理無關舊設定。