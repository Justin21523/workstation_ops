# 工作站總原則摘要（完整版在 claude.ai 專案《專案總目標與定案架構紀錄》）
- 以真實結果驗收，禁止假測試、mock、無止境盤點；區分 planned / dry-run / real / verified / approved。
- 評估要誠實：調參集和保留集分開報告；隨機步驟要報告多次結果，不挑最好的一次冒充常態。
- 3D 交付分層：preview / mesh / textured / rigged_animated / game_ready，report.json 的 delivery_tier 只能標到實際驗證過的層。
- 非商用元件要列進 report.json 的 noncommercial_components。
- 動畫語境：西方 3D 動畫與電影式表演（Pixar 為參照），排除日系動漫風格與術語；未確認的美術細節（材質、比例、色彩、燈光、鏡頭）列選項給 Justin 決定，不擅自定案。
- 前情真實性：AI 提案、dry-run、已否決草案不可當成已發生的正式前情。
- 3D 品質：在本機盡量接近 Tripo 等級，不付費比較；各種開源方法都要實測，每種能力最後只留 1–2 個最好的，落選的封存到 /mnt/backup6tb 後刪除。
- 目錄：工具 /mnt/c/ai_tools、模型 /mnt/c/ai_models、專案 /mnt/c/ai_projects；新增或修改的檔案扁平備份到 ~/Downloads（唯一前綴、SHA256SUMS、SOURCE_MAP、正確副檔名，不含權重和 token）。
- 保護資產（LoRA、RVC、p12 證據）不可覆寫；sudo 寫成腳本交給 Justin；不改 ai-comfyui 正式 unit；h3 程式碼改動要先經核准。
- R9700 專職 LLM（ai-llm 8080），不跑 3D；3D、影片、圖像在 RTX 5080。
- 每個新能力都要做成日常可用的指令。新能力同步註冊成 slash 或快捷指令。Justin 是 Linux 初學者：自己讀系統資訊、自己測試，不要求他手動查路徑或拼接指令。回覆用繁體中文（台灣），技術名詞保留英文。

## 停損原則
- 同一個問題連續兩輪沒有實質進展，就記錄成已知限制並往下走，不無限循環。

## 里程碑與定案原則
- M13 之後每個底座里程碑的驗收報告都要有「H3 對接點」一節。
- 重大定案同步更新 CURRENT_STATE.md。
- Bot 與服務設定以最少改動達成功能為原則，不整理無關舊設定。
- 警報腳本優先、模型只寫摘要：監控與告警用腳本（不經 LLM），Hermes／模型只負責把腳本輸出整理成摘要；數字一律來自工具輸出。
- 外部生態任務自動轉給 OpenClaw：安裝第三方技能、執行陌生程式碼或下載的專案、造訪可疑網站，一律用 openclaw_task 轉交沙盒，不以 justin 身分執行。


- 單一窗口：Justin 交代給 Hermes 的事，結果（含檔案）一律由 Hermes 回傳；OpenClaw 只在 Justin 直接私訊它時才自己回覆（hooks 任務固定 deliver=false，結果由 openclaw-relay 轉送）。H3 之後的審核通知也走同一個出口（Hermes bot）。

- 生產環境升級一律先快照、回歸測試、失敗自動回復；回復必須連同 state／資料庫一併還原（M13-6d 教訓：OpenClaw state DB 升版後舊版無法啟動）。

- ComfyUI 回歸基準（H3）：暖機連續 3 次渲染中位數 <= 97.97 秒，冷啟動（重啟 ai-comfyui 後第 1 次）<= 115 秒；升級時實跑 1 冷＋3 暖並記錄 4 個數字（說明見 ai_tools/ops/acceptance/baseline_comfy0.46.2/README_H3_STANDARD.md）。

## 聲音處理原則（Justin 定案，2026-12-04）
- 聲音處理必須通用：不得針對特定角色或特定錄音調參數或寫死門檻。任何角色、任何來源、任何品質的參考音走同一條流程（voice-intake）；角色新增或換素材時重跑即可。
- 原始參考音唯讀；所有產出都是衍生檔，記錄來源、處理步驟、sha256。判定門檻由整份角色名單的分布自動校準。

## 片段品質關卡原則（H3-3b3，2026-12-04）
- 每支說話輪次片段依序過文字（含句首句尾 2 字）、聲紋、嘴型三道自動檢查；判不出來一律列 human_review，不猜。
- 規則必須通用（任何角色、任何人數），不得針對特定角色或錄音調參；看著人工標註調過的規則，報告要標明是調參集。

## 對話片段共識（H3-3b4，2026-12-05）
- 一支片段一個聲音只是底層渲染方式，成片可以在幾秒內多人交錯對話。
- 換人節奏要自然緊湊。
- 兩人同時重疊講話列為 H3 專屬階段的項目。
- 品質目標以「第一次渲染就成功」為主指標，重抽只當保險。

## 接點連續與空景無人規範（H3-3b5，2026-12-05）
- **Trim-Aware Continuation**：說話續拍必須依前支真實 `speech_out` 計算 `17g+5` 網格最佳切點 `F_cut`，裁短 AV latent 並鎖定組片前尾 `trim.end_sec = F_cut / 24.0` 與後頭 `0.0s`，換人預設採用 `short`（5/5 context）。
- **純 CPU 接點檢核**：所有 CPU QC 工具（含 `h3-dialogue-qc`、`h3-speaker-qc`、`h3-people-qc`、`h3-join-qc`）強制 `CUDA_VISIBLE_DEVICES=""`；禁止在接點放寬超過 12% 人物位移或忽略人物消失／無故新增。
- **空景無人固定路徑**：`people_policy="empty"` 的場次在 `v3` 模式下優先使用鎖定之無人首幀板（或 `img-gen`＋CPU `h3-people-qc` 自動補拍）與 `h3_empty_fl2va_i2v`（`minimax_h3_fl2va` I2V），不與人物參考預設圖混用。

## 開發順序與多 Agent 架構定案（H3-3c0，2026-12-05）
- **H3 核心穩定後回主線**：依 **H3-3c0 → H3-3c-1（多人／換場／運鏡動作壓測）→ H3-3c-2（Cydonia 端到端與長片驗收）** 順序完成 H3 核心穩定，隨後立即回到原主線開發 **M14～4-E 基礎建設**。
- **Studio 大改延後並先做 Deep Research**：H3 Production Studio 完整 UI 重構、RAG／Agents 主動分析素材與雙向審查同步，列為 **M14～4-E 基礎完成後再單獨開專題大改**（動手前須先進行專屬 Deep Research）。
- **Discord 與多 Agent 分工（更新 2026-12-05）**：改採 **Hermes 總協調＋各專屬獨立 App Bot**（例如未來獨立 `Minimax H3 Notifier` 專責接管 H3 通知、OpenClaw 沙盒、Elio Bot 語音、未來 3D／遊戲專屬 Agent App）；每個重大專屬 App 以獨立 Notebook 分門管理。
- **測試防洗版與嘴型鐵律**：測試 run 一律透過 `h3_test_flag` 累積式註冊 `episode_ids`／`clip_ids` 並在通知入列當下寫死 `target_json["test_run"]=true`，阻斷跨集／重啟外洩至公開 Discord；`h3-speaker-qc` 當 `others >= own * 1.5` 且 `others >= 0.015` 時直接判 `FAIL_WRONG_MOUTH`。

## 同場景自然過渡定案（H3-3c-1b，2026-12-05）
- **同場景一律帶畫面續拍（`5/5`）**：同一場景內的角色對話、走位、鏡頭移動或新角色進出畫面，一律走帶視覺上下文的續拍（`5/5` 接續），禁止在同場景內無故切為不帶畫面的 `START`；`START` 僅限劇本明確切換地點／場景或時間跳躍時使用。
- **同人連講亦改 `5/5` 續拍**：H3-3c-1 實證 `CONTINUE (22/22)` 於同人連講續拍時高機率吞句首詞，`v3` 模式下同人續拍預設亦改為 `same_speaker_context_mode="short"`（`video=5 / audio=5`），並保留 `legacy` 選項向後相容。

## 長片編排與對白 QC 通用規範（H3-3c-2，2026-12-06）
- **數字詞雙向等價正規化**：`dlg_align` 固定進行 `0–100` 英文基數詞／序數詞 ↔ 阿拉伯數字等價轉換，消除 ASR 轉寫誤殺。
- **空景底圖與人物接續隔離**：劇本顯式空景（`present_subject_keys=[]` 且無說話／語氣事件）保留空景編譯並與已鎖定 `empty_plate_reference_id` 綁定；空景結束轉入人物登場時必須走 `START + dissolve` 建立人物視覺基準，不得對無人潛變量做 `5/5 CONTINUE`。
