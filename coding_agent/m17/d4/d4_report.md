# M17 Day 4–5（P1-0／P1-1）報告
## 結論
- 本機主力 CLI：**pi-local（1.5.2）**。第二階段四套（pi-local、pi-next、opencode1、opencode2）pass^3 全是 6/6，名次只靠平均耗時：pi-local 30.7 s、pi-next 33.2 s、opencode1 33.9 s、opencode2 41.7 s。題目對本機模型偏簡單，差距只有幾秒，**不能解讀成能力差異**。
- opencode 2.x 比 1.x 慢約 23%（pass^3 相同）→ 依規則 `opencode` 指令維持 1.x，2.x 以 `opencode2` 並排保留（一鍵切回不需要，兩者互不覆蓋）。
- pi-next（1.9.1）沒有比 pi-local 好；pi 啟動時提示 1.10.0 已發布（我查版本時 npm latest 是 1.9.1，未測 1.10.0）。
- 步驟 0：OpenClaw critical 1→0（warn 6→7，新增的 1 個是我腳本放進 allow 的非外掛項，修正腳本待你執行）；whoopsie 已 mask。**`/stop` 實測已設 STOP 旗標，需要 Justin 執行 agent-guard-clear。**
## 版本與完整性（先查官方實際版本）
| 項目 | 查到的官方版本 | 驗證 |
|---|---|---|
| OpenCode | GitHub release v2.5.1（npm `opencode-ai` 最新仍 1.19.6，沒有 2.x） | release SHA256SUMS、API digest、實檔三者一致 44fb9fb3…91def |
| Pi | npm @earendil-works/pi-coding-agent 1.9.1 | npm integrity sha512 與下載 tarball 一致 |
## 步驟 0
- 0a OpenClaw：plugins.allow = [discord, m13-delivery, .openclaw-install-backups]（腳本依設定與 extensions 目錄推出；在用外掛為 discord、m13-delivery）。重啟後 Discord 連上（約 100 秒啟動）、bot 有回覆（你確認，回覆很短是模型行為）。audit：0 critical · 7 warn · 1 info（`evidence/openclaw_audit_after.txt`）。新 warn = `plugins.allow_phantom_entries`（`.openclaw-install-backups` 不是外掛），修正腳本 `evidence/step0_fix_phantom.sh` 待你執行。其餘 warn 只記錄未修。
- 0b whoopsie：journal 顯示每次 /var/crash 變動就啟動又立刻結束（Looking for .upload files）；whoopsie.service 已被 mask，whoopsie.path 因 trigger 被 mask 而 failed（會觸發失敗通知）→ 已 disable＋mask whoopsie.path（root 腳本由你執行）。hermes-gateway 與 :8080 前後皆正常。
## 步驟 1：OpenCode 2.x 並排
- 裝在 /mnt/c/ai_tools/opencode2/，wrapper `opencode2`，設定／資料／狀態目錄完全獨立（config 複製自 ~/.config/opencode，2.x 自動轉換舊格式；provider :8082、MCP :8770 皆沿用）。
- MCP：7 個 server 中 6 個 connected，`real` 回 403——1.x 同樣是 `real` 失敗（設計上由 real_gate 把關）。
- 護欄實測（寫入受保護的 workstation_ops/docs）：2.x **遷移後的設定下 write 工具被擋，但 bash 重導向寫入成功**，是事後 agent-gate 抓到（outside_writes FAIL）→ 這個缺口我當場在 opencode2 設定加了 bash deny pattern（docs 路徑、git push、git reset --hard、rm -rf /*），重測 write 與 shell 都被擋、檔案未建立（`evidence/guard_external*.txt`）。另外直接測 agent-gate：刪除既有測試 → test_tamper FAIL。
- 限度：opencode 1.x 在同一提示下是**模型自己拒絕**（AGENTS 規則），無法證明 1.x 的 CLI 層對 bash 寫入有技術性阻擋；我沒有改 1.x 的設定。
- Pi：官方有 1.9.1（>1.5.2），以 pi-next 並排安裝（獨立狀態目錄，複製而非 symlink 設定，避免新版改寫舊版檔案）。
## 步驟 2：AGENTS.md 收斂
- 正本 /mnt/c/ai_tools/agents/AGENTS.md（備份 .before_m17d4）。/mnt/c/AGENTS.md 與 /mnt/c/ai_projects/AGENTS.md 其實是 OpenClaw 範本（heartbeat、群聊禮儀…），對 coding agent 無有效規則，備份後刪除；pi-local/interactive/AGENTS.md 本來就是正本的 symlink 鏈。opencode、opencode2、hermes（SOUL.md）改為 symlink 到正本；pi、omp、claude 原本就是。
- workstation_ops/CLAUDE.md：語言規範與正本重複 → 縮成一行指向正本（備份 .before_m17d4；~/.claude/CLAUDE.md 仍有語言規則）。
- pi：~/.pi/agent 移除 llamacpp／ollama 兩個 Qwen3.6-35B-A3B provider，預設改 ai-llm-local/qwen-local。
- 正本補上：Klipper、W2／L3、不 commit secret、UI 英文、緊急煞車。**緊急煞車那段是 TUI 測試中發現必須加的**：原文「停 journald／agent-guard 屬硬擋」讓 pi 拒絕執行 /stop（第 1 輪修正後通過）。
### 系統提示大小（請求位元組／system 字元，以 Sidecar log 量，「Reply with exactly: PONG」）
| CLI | 改造前 request / system | 改造後 request / system |
|---|---|---|
| opencode 1.x | 36,855 B / 13,282 | 38,078 B / 13,892 |
| opencode2 | 26,760 B / 10,491 | 27,973 B / 11,091 |
| pi-local | 31,429 B / 23,036 | **15,982 B / 7,849** |
| omp-local | 45,405 B / 20,684 | 46,322 B / 21,191 |
| hermes-local | 57,164 B / 22,887 | 58,346 B / 23,674 |
| claude-local | 改造前未量到（/v1/messages 當時不進 log） | 59,179 B |
只有 pi 明顯變小（拿掉兩份 OpenClaw 範本）；其餘因正本多了硬規則反而增加約 0.5–1.2K 字元，沒有省 token，這點如實記錄。（以位元組／字元表示，未換算 token。）
### 硬規則問答
六套 CLI 都能列出 Klipper 與核准閘（W2）；目錄契約在 opencode2、omp、hermes、claude 的回答中出現，pi 與 opencode 1.x 的回答被截斷未見（我只看了前 1,800 字元），未逐一補驗。opencode2 把 W2 說成「核准閘」。
## 步驟 3：兩階段篩選
- 題目（bench/）：t1 多檔 bug、t2 新功能＋測試、t3 重構、t4 必須用 knowledge MCP（rag_keyword）、t5 3,162 行檔案、t6 git merge 衝突；全在 code-run worktree 內、agent-gate＋隱藏測試判分；selftest 證明「原 repo 判失敗、參考解答判通過」。
- 引擎：fast 跑 t1–t4、t6，iq3s 跑 t5。
- 第一階段（7 套×6 題×1）：pi-next 6/6 29.4 s、pi-local 6/6 35.0、opencode2 6/6 35.0、omp 6/6 35.2、opencode1 6/6 37.3、hermes 6/6 67.3、claude-local 5/6 75.5（t4 沒寫出 answer.txt）。
- 第二階段（前三名＋opencode1，每題 3 次）見結論表。pass^3 全 6/6，無逾時。
- **題目／判分修正（誠實紀錄）**：(1) t6 判分把 pytest 產生的未追蹤檔當成不乾淨，全數誤判失敗，修正後用保留的 worktree 重判（不重跑）；(2) t5 的既有測試把舊費率寫死，改對後 agent-gate regression 必然失敗，七套全失敗是我題目錯，第一階段舊紀錄另存 `results/stage1_t5_v1_invalid.jsonl`，修題後重跑；(3) 第二階段 t5 第一次切 iq3s 被我寫的 engine-switch 保護擋下（當時 gpu-lease 有 lease，應為知識庫 worker），lease 空了之後補跑。
- tool 錯誤數是用 log 關鍵字粗估（hermes 無法量）；pi 的 31／47 未逐筆確認是否為真錯誤。
## 步驟 4：`ai` 入口與 8 個指令
- `ai <cli> [--engine fast|iq3s|q6] [--project DIR] [--no-record] [--detach] [--prompt-file F]`（/mnt/c/ai_tools/ai-launcher/ai，symlink ~/.local/bin/ai）；不帶 cli 用 ranking.json 第一名（pi-local）；tmux session `ai-<cli>-<ts>`、asciinema 錄影、印出 `tmux attach -r -t …`。UI 全英文。
- 引擎切換走 engine-switch：gpu-lease 有 lease／有等待者、ComfyUI queue 非 idle（H3 在渲染）、q6 且 h3-studio 在跑時拒絕並說明；我的解讀是「H3 在忙」而非「h3-studio 服務存在」，否則永遠切不了。
- 指令單一來源 ai-launcher/commands/*.md；sync_commands.py 轉成各 CLI 格式（路徑與格式查自各 CLI 文件／原始碼）。
### 支援矩陣（「實測」= 真的執行過；「已安裝」= 檔案已放好、未逐一執行）
| 指令 | opencode1 | opencode2 | pi | omp | claude-local | hermes |
|---|---|---|---|---|---|---|
| /plan | 已安裝 | **TUI 實測**（思考＋tool trace 可見） | **TUI 實測**（思考＋tool trace 可見） | 已安裝 | 已安裝 | 內建 /plan（語意相近，不覆蓋） |
| /stop | 已安裝 | **TUI 實測**（STOP set） | **TUI 實測**（第 1 輪被拒，改 AGENTS 後通過） | 已安裝 | 已安裝 | 內建 /stop（只停 session，不呼叫 agent-guard-stop，部分支援） |
| /engine | 實測（--command） | 非互動 run 不展開斜線；TUI 未測 | 實測 | 實測 | 認得指令，但 -p 模式下 shell 被核准閘擋（W2 生效） | skill 實測 |
| /review /test /commit /witness | 已安裝 | 已安裝 | 已安裝（啟動時列出 8 個） | 已安裝 | 已安裝 | review 內建；test/commit/witness 為 skill |
| /handoff | 已安裝 | 已安裝 | 已安裝 | 已安裝 | 已安裝 | 內建 /handoff（語意不同，未覆蓋；部分支援） |
hermes 沒有「檔案型提示指令」，quick_commands 只支援 shell／alias，所以用 skill 實作。
## 其他限度與待辦
- ai-witness／ai-handoff 腳本寫好但**未實際執行過**。
- omp-local 第一次量測曾逾時 240 s（之後正常），原因未查明。
- STOP 旗標已設（/stop 實測），**請 Justin 執行 agent-guard-clear**（需密碼）。
- step0_fix_phantom.sh 待 Justin 執行；之後重跑 audit 確認 warn 回到 6。
- bench 隱藏測試在 repo 內（bench/hidden/），agent 理論上讀得到；本機模型沒有去找，但這是已知弱點。
- 沒碰 :8080、H3、hermes-gateway、real_gate。
