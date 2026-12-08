# 工作站現況（2026-12-01 3D 第一階段結案）

## 已完成

4-A2 圖像、Cydonia、H3 Planner、4-A3 LTX-2.5（ltx-preview）、Phase 1 電腦自動化（agent 沙盒、kwin-mcp、pw-mcp-gated）、M-MON GPU 監控、4-B／4-B2（asset3d、motion3d）、M11～M12d 3D 第一階段。

## 3D 最終預設（不要擅自改回）

- asset3d：--pose-spec auto \--split p3sam \--garment s1 \--legs auto \--skirt-chains off \--rig-tries 3 \--proportion auto  
- motion3d：--proportion auto  
- 還原：bash /mnt/c/ai\_tools/media/asset3d/restore\_defaults.sh（--new 切回新預設）  
- 使用說明：/mnt/c/ai\_projects/assets3d/README\_使用說明.md；結案文件：/mnt/c/ai\_projects/assets3d/M12\_3D\_closure.md

## 3D 已知限制（留給 RTX 3090）

及地斗篷與寬袖長袍失敗；長裙在蹲下、跳躍、迴旋踢時腿會穿出；Q 版尾巴 1/5；偶發腳滑與穿地。3090 項目：X-Part 分件衣物、TRELLIS 64³、Puppeteer。

## 下一步

M13 雙引擎大腦 v0：Hermes Agent（受信任核心，justin）＋ OpenClaw（agent 沙盒）。規格由 Justin 在新對話中提供。 之後依序：M14 ai-inbox＋統一 RAG＋gpu-lease-scheduler → M15 自造工具工廠 → 4-C Elio 語音 → 4-E 三卡 → Graphiti。M16 創作模型盲評穿插進行。

## 長期專屬大型目標（底座完成後展開）

H3 Production Studio 深度升級專案：全面整合本工作站已建成的 AI Agents、多模態 RAG、動畫素材影片自動分析、角色關係與劇情連貫引擎（DR-1～DR-6），打造可智能化逐段生成並串接成完整高品質長片動畫的自動化創作系統。

## 不擋進度的待處理

h3 episode af7a4820 資料問題；DR-5 重試；h3 兩個 commit 待 push；W2 白名單；休眠喚醒的 GPU 監控未實測。

## 中長期專屬專案定位

H3 Production Studio 是完整長片動畫的核心 App。底座（M13 雙引擎大腦、M14 多模態 RAG、M15 自造工具、4-C Elio 語音、4-E 三卡）完成後，開獨立大型階段深度開發，結合 AI Agents、多模態 RAG、素材影片自動分析、角色與劇情關聯理解（DR-1～DR-6），讓系統逐段生成並串接成劇情、對白、畫面都合理的完整長片。

## M13 六階段拆解

- M13-1：Hermes 連通 LLM  
- M13-2：Discord 入口  
- M13-3：受信任 skill 與 MCP  
- M13-4：W2 按鈕與稽核  
- M13-5：OpenClaw 沙盒  
- M13-6：雙引擎協作與每日巡檢

## M13-1 狀態（2026-12-01）：verified

- Hermes Agent v0.13.0 → v0.23.5（stable），provider=custom 連 [http\://127.0.0.1:8080/v1（qwen-local）；T1～T3](http://127.0.0.1:8080/v1（qwen-local）；T1～T3) 實測通過（T1 回覆把 strata 誤稱 llama-server）。  
- 定案（Justin 選定）：留 v0.23.5 並隔離。舊 hermes-gateway.service 移出、18 個舊排程暫停、26 個 .env 的 DISCORD\_\* 加註解、13 個 openclaw MCP 停用。gateway 只在使用時自動啟動，閒置 10 分鐘結束，未安裝成 service。  
- 指令：hermes \-z "問題" \-t terminal；寫碼前端仍用 hermes-local。注意 \-z 會略過核准提示（M13-4 處理權限）。  
- \~/.openclaw 存在（未動）。原本機修改在 \~/.hermes/hermes-agent 的 git stash@{0}（M13-2 前檢視）。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_1\_report.md；隔離還原：m13/restore\_isolation.sh（未實際執行過）。  
- M13-2～M13-6：planned。

## M13-2 狀態（2026-12-01）：verified（1 項偏離、1 項未測）

- Discord 入口上線：systemd \--user 的 hermes-gateway.service（常駐、Restart=on-failure、MemoryMax 1536M）；取代 M13-1「gateway 只在使用時啟動」的狀態。bot：Hermes Qwen3.6 ROCm；白名單只有 Justin；忽略所有 bot。  
- Discord 工具只有 clarify、skills\_list、skill\_view、web\_search、web\_extract（plugin discord-guard 把關）。  
- 常駐服務只載入 default profile；ailocal 為 standalone（hermes-local 用自己的臨時 gateway，此為偏離）；其他 24 個 profile 停放。  
- 未測：非白名單真人帳號。停用方式：systemctl \--user disable \--now hermes-gateway。不要執行 M13-1 的 restore\_isolation.sh。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_2\_report.md。M13-3～M13-6：planned。

## M13-2 定案

- Discord 工具面在 M13-4 W2 完成前不含執行類工具。  
- 舊 bot-to-bot 修改不套回。

## M13-3 狀態（2026-12-01）：verified（附已知限制）

- 受信任 skill：/mnt/c/ai\_projects/agent\_skills/trusted/（workstation-status、ai-llm、ltx-preview、asset3d、motion3d、h3-studio）；6 個過時自建 skill 移到 \~/.hermes.m13\_3\_\*/archived\_skills/。  
- Discord 新增唯讀工具 ws\_status、h3\_status（plugin discord-guard，經 tool\_call 呼叫）；仍無任何執行類工具。  
- 稽核：/mnt/c/ai\_projects/agent\_audit/brain\_YYYYMMDD.jsonl（目錄 justin:agent 775）。  
- E1、E2、E5 一次通過；E3、E4 第 2 輪通過；模型偶爾會加 skill 沒有的建議。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_3\_report.md。M13-4～M13-6：planned。

## M13-4 狀態（2026-12-01）：verified（附已知限制）

- Discord 開放 terminal、file、execute\_code、delegate\_task（上限 3）、memory；kwin、computer\_use、cron 未開。  
- 三級權限在 plugin discord-guard（policy.py）：自動／一次性按鈕（10 分鐘逾時）／硬拒絕。本機 CLI 不受此分級限制。  
- 長任務與切模型：agent-job（/mnt/c/ai\_tools/agent/agent-job），完成時 Discord 通知。  
- 稽核目錄 justin:agent 1775；紀錄含 tier、decision、approver。  
- 注意：核准即完整權限（帳號有 NOPASSWD sudo）；hermes update 後要重跑 m13/m13\_4/preflight.py。  
- H3 的 Discord 通知 401：M13-4b 已修。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_4\_report.md。M13-5、M13-6：planned。

## M13-4 定案

- Discord 改為三級權限、自主優先。（取代 M13-2「M13-4 完成前不含執行類工具」）  
- H3 程式碼與資料庫對 Agent 唯讀；寫入類功能需先經 Justin 核准修改 h3。

## M13-4b 狀態（2026-12-01）：verified（附已知限制）

- 放寬自動層：多行／變數／\$()、agent\_work 與 /tmp 的改刪、對外 GET、通過靜態檢查的 Python；ltx\_previews／assets3d／motions 刪除覆寫仍要按鈕。  
- 排程與子代理已驗證受管。升級 Hermes 一律用 hermes-safe-update（只做過 dry-run）。  
- LoRA、RVC 權重與索引檔 12030 個已 chattr \+i（資料夾本身未鎖、新檔不受保護）；要改動先 sudo bash m13/m13\_4b/root\_m13\_4b.sh undo chattr。  
- H3 Discord 通知改用 Hermes bot，測試通知送達；desktop 通知仍會累積，約 24 則後可能再次卡住（需改 h3）。  
- DM 不引用、頻道直接 reply（auto\_thread false）；附件存 agent\_work/inbox/。每日暫存清理 media-tmp-clean.timer。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_4b\_report.md。M13-5、M13-6：planned。

## M13-4b 定案

- 除危險變更外全授權模型處理（分析、查詢、整理、生成、工作區檔案）。

## M13-4c 狀態（2026-12-01）：verified（附已知限制）

- Discord 開啟 slash 指令；危險指令由 discord-guard 封鎖。快捷指令：/ws、/h3、/jobs、/cancel、/model （不經 LLM）。  
- 新指令 img-gen（flux／qwen／qwen-turbo，透明背景限 qwen），輸出 /mnt/c/ai\_projects/images/。ltx-preview 新增 \--size 1024x576。  
- Discord 可用沙盒瀏覽器（pw）：瀏覽與截圖自動；送出、登入、個資、付款、上傳要按鈕。  
- 暫存清理改垃圾區（agent\_work/.trash，7 天、20 GB）；chattr-new-assets 每天 04:45 鎖新模型檔（要改模型：root\_m13\_4c.sh undo 與 root\_m13\_4b.sh undo chattr）。  
- H3 已套用兩個經核准的修正（desktop 通知不再堵塞、只回應 h3- 指令、指令回覆公開），repo 尚未 commit；之後改 H3 一律走 h3-apply-patch 按鈕。  
- OpenClaw bot 的舊全域指令已清除。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_4c\_report.md。M13-5、M13-6：planned。

## M13-5 狀態（2026-12-02）：verified（附已知限制）

- OpenClaw 2026.11.13 重建為不受信任區：Discord 上的第二個 bot，systemd 服務 openclaw-gateway（User=agent、agent.slice、bwrap 沙盒、agent-netguard 把關），只聽 127.0.0.1:18789，連本機只准 8080。  
- 沙盒內不跳按鈕：可裝 ClawHub skill（只進 agent\_work/staging\_skills）、下載並執行陌生程式；看不到家目錄、備份碟、H3、模型。H3 與 OpenClaw 完全隔離。  
- 一鍵停止：agent-kill（不會被拉回）；啟動：sudo systemctl start openclaw-gateway。稽核：agent\_audit/openclaw\_YYYYMMDD.jsonl（root 轉寫）。  
- 舊版封存在 /mnt/backup6tb/archive\_m13\_5\_openclaw\_20261201\_213541.tar.zst（舊版金鑰未撤銷）。  
- Hermes：第三方 skill 與陌生程式改請你傳給 OpenClaw；按鈕卡片改摘要；同資料夾的小修改核准一次 30 分鐘內不再問；home channel 為私訊。  
- 報告：/mnt/c/ai\_projects/workstation\_ops/m13/m13\_5\_report.md。M13-6：planned。

## M13-5 定案

- 不受信任的程式與第三方 skill 只在 OpenClaw 沙盒執行；沙盒內不跳按鈕，邊界靠作業系統層隔離。