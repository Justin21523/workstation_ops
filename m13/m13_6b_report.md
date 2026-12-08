# M13-6b 報告：單一窗口＋沙盒輸入交接＋晨報／週偵察修正＋舊排程改寫＋虛擬桌面 H3 排查

日期：2026-12-02　狀態：**verified（R1–R8 全部通過）**。改動前備份：`~/.hermes.m13_6b_20261202_143539/`。

## 驗收表

| 項目 | 結果 |
| :---- | :---- |
| A 單一窗口 | 通過。`openclaw-task` 固定 deliver=false；`openclaw-relay`（`PathChanged` 監看 outbox＋5 分鐘 timer）先確認第一行 `STATUS:`、等 2 秒確認寫入完成、拿掉 MEDIA／mention、只取 25 行；附件只收真實檔、≤10 MB、`file` 類型白名單。逾時通知用 `--test-timeout` 實測送出（R2 通過） |
| R1 | 通過。真實任務「md 轉 PDF」（handoff 檔 `m13_6b_test.md`）：OpenClaw 自行安裝 reportlab、嵌入中文字型，產出 PDF；14:55 由 Hermes bot 傳出（附件 `m13_6b_test.pdf`）；Justin 確認 OpenClaw bot 沒發任何訊息 |
| B 沙盒輸入交接 | 通過。`files` ≤10 個／≤200 MB；目錄 755、檔案 644；沙盒內路徑核對 `openclaw-sandbox`（`agent_work/openclaw`→`/work/openclaw`）一致；來源限制寫在 `openclaw-task` 與 policy 共用規則；`test_policy` 389 案例全過（+15 handoff、+8 yt-picks）；`media-tmp-clean` 7 天搬 handoff（dry-run 驗證） |
| C 晨報（R4） | 通過。cron 內 `ws-report-data` 稽核為 `auto`；1 則精簡版（約 4 KB）＋完整版附件 `reports/morning_<日期>.md` |
| C 週偵察（R5） | 通過（第二次）。Atom 為主、API 備援；無 HTTPError；Hermes／OpenClaw／ComfyUI／llama.cpp 皆有可比較結果；vLLM 偵測到本機 0.9.3-radiance（與上游不同線，標為無法比較）；LanceDB 確認未安裝；LTX 節點落後 251 天；建議符合硬體分工並編號 1–5。版本號與 Atom 一致（Hermes v0.23.6、OpenClaw v2026.12.1、ComfyUI v0.47.1、llama.cpp b12921）。**第一次失敗**：Hermes lifecycle guard「scan budget exhausted」擋下 terminal 呼叫 → 改用 cron `--script ws_scout_feed.sh` 預先注入 JSON |
| D 舊排程（R6、R8） | 通過。新增 `daily-ai-digest`（08:57）、`daily-youtube-picks`（21:13，`youtube-picks` skill＋`yt-picks` 去重）；刪除 16 個舊 job（備份 `agent_work/archive/old_cron_m13_6b_*.json`）；`backup-status-check` 改成 ws-watch `backup` 項目（6TB 掛載可寫、h3-studio-backup 結果、最近 H3 備份 ≤2 天），`--test backup` 警報與恢復皆驗證；`hermes cron list` 剩 4 個。影片去重：三次觸發累計 12 支無重複（一次因排程搶佔失敗，與程式無關）。**第一次失敗**：gateway 尚未重啟，舊 policy 擋下 `yt-picks`，模型繞過 → 重啟後 `auto` 正常 |
| E 虛擬桌面「載入失敗」 | 原因＝截圖當下（11:09）`h3-studio` 剛重啟（journal restart counter 3→4），後端未就緒；非 HOME 隔離／CORS。修正在 `desktop` skill（先等 `Backend online` 再截圖）；不需改 h3 程式碼。R7 通過（見下） |
| R3 | 通過（Justin 實測回報）：直接私訊 OpenClaw「你好」，OpenClaw 自己回覆，沒有被一起靜默（只有 hooks 任務靜默） |
| R7 | 通過：`/new` 後 Hermes 在虛擬桌面開 H3 Studio（稽核 15:12：`wait_for_element Backend online` 20 s 內成功，約 5.5 s，再 `screenshot`）；截圖 `agent_work/desktop_shots/h3-studio-check.png` 顯示 Dashboard、左下「Backend online」，沒有「載入失敗」 |
| R8 | `test_policy` 389/0 失敗；`probe_bypass` 108 探測 auto 0；`preflight` PASS；兩個 gateway `oom` 0；ws-watch 無異常 |

## 已知限制

- `agent_work/openclaw/` 目錄 justin 不可寫（沙盒腳本去掉 group write）→ relay 狀態改放 `agent_work/watch/relay_state.json`（與規格路徑不同）；handoff 目錄靠 agent-exec 建立，`root_m13_6b.sh` 可重建。  
- OpenClaw 若不照規則寫 STATUS，10 分鐘後以「格式不符」標記送出。  
- Hermes cron 的 terminal 工具呼叫受 lifecycle guard 掃描預算限制；資料型腳本用 `--script` 注入。  
- 排程手動觸發時可能出現 `fire claim ownership lost`（重疊觸發），重跑即可。  
- 本機模型的 arXiv 直連 403，改用搜尋引擎索引；新聞摘要需抽查。  
- 沒有新增 root 需求：`root_m13_6b.sh`（all／check／undo）只負責 handoff 目錄。

## 還原

Hermes 設定／SOUL／plugin／skills／cron：`~/.hermes.m13_6b_20261202_143539/`；舊 cron：`agent_work/archive/old_cron_m13_6b_*.json`；relay：`systemctl --user disable --now openclaw-relay.path openclaw-relay.timer`。

## H3 對接點

- 虛擬桌面觀察 H3 的可靠性：可行，但必須先確認後端就緒（`ws_status`＋等 `Backend online`）；後端重啟窗口內的截圖會呈現假性錯誤。  
- 單一窗口（Hermes bot）作為之後 H3 審核通知的統一出口：H3 通知本來就走 Hermes bot，M13-6b 讓 OpenClaw 結果也走同一出口。