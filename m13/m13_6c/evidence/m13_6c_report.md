# M13-6c 報告：刪除 YouTube／AI 摘要排程＋建立新的 Hermes 排程組

日期：2026-12-02　狀態：**verified（S1–S7 全部通過）**。改動前備份：`~/.hermes.m13_6c_20261202_152252/`。

## 排程總表（hermes cron list 剛好 6 個）

| 名稱 | 時間 | 資料腳本（/mnt/c/ai\_tools/agent/，Hermes 不能改） | 完整版報告 |
| :---- | :---- | :---- | :---- |
| morning-report | 每天 08:47 | ws-report-data（H3 一行摘要、todo） | reports/morning\_\<日期\>.md |
| h3-weekly | 週一 09:13 | h3-week-data（sqlite 唯讀＋/health＋journalctl） | reports/h3\_weekly\_\<日期\>.md |
| creative-trends | 週三 20:07 | trends-data | reports/creative\_trends\_\<日期\>.md |
| creative-weekly | 週六 20:17 | assets-week-data | reports/creative\_weekly\_\<日期\>.md＋thumbs/week\_N\_\<日期\>.jpg |
| weekly-scout | 週日 10:17 | ws-scout（路線圖擴充，23 項） | 只在 DM |
| monthly-maintenance | 每週日 11:07，gate 只在當月 1–7 日放行 | maint-data | reports/maintenance\_\<日期\>.md |
| config-backup.timer（無模型） | 週日 03:37 | config-backup | 6TB:/mnt/backup6tb/config\_backups/\<日期\>/ |
| 全部用 cron `--script` 預先注入腳本輸出（沿用 M13-6b 做法），模型不呼叫任何工具；稽核沒有 no\_approval\_channel 或 hard\_deny。 |  |  |  |

## 驗收

| 項目 | 結果 |
| :---- | :---- |
| A 刪除 | 通過。刪除 daily-youtube-picks、daily-ai-digest；`yt-picks`、skill、`agent_work/youtube/`、sandbox 的 `youtube_*`（含 11 個 .py／.txt／.md）先封存到 `/mnt/backup6tb/archive_m13_6c_youtube_<ts>.tar.zst` 與 `..._extra_<ts>.tar.zst`（`zstd -t` 通過）再刪除；policy、SOUL、test\_policy 無殘留（grep 0） |
| S1 | 通過：cron 剛好 6 個；`config-backup.timer` enabled／active（下次 12-06 03:37） |
| S2 | 通過：六個各手動觸發，各 1 則並附完整版（creative-weekly 附 4 張縮圖＋完整版）；稽核無 no\_approval\_channel／hard\_deny。抽驗：H3 週報的 5 次 render、平均 78.2 s、待審核 10 與腳本一致；晨報 H3 一行、待辦、稽核數字與腳本一致；週偵察版本與 Atom 一致；維護報告 chattr 12030／15029 與腳本一致 |
| S3 | 通過：creative-trends 抽 5 個連結 curl 皆 200；腳本層過濾 anime／manga／日系關鍵字，挑選內容無日系動漫 |
| S4 | 通過：縮圖 4 張皆 JPEG、寬度 ≤640（640×640、640×360、640×352）；封存建議本週無（沒有 \>30 天的大檔），腳本只輸出文字與指令；執行前後檔案數 28665／28665 |
| S5 | 通過：手動執行一次，6TB 出現 `config_backups/2026-12-02`（1642 檔、358 MB）；密鑰比對（3 個已知密鑰值）0 命中，且植入測試值能被偵測（正向對照）；保留策略用 9 個暫時空資料夾＋`--dry-run` 驗證：10 份中會刪最舊 2 份、保留 8 份（沒有實際刪除）；ws-watch `--test config-backup` 警報＋恢復通過；腳本失敗時也會寫 ok=false 供 ws-watch 警報（首次 rsync mkdir 失敗曾實測） |
| S6 | 通過（Justin 在 DM 傳「【測試】S6 驗證用待辦 做完了」）：臨時待辦 \#2 被標記完成（`justin_todo.json` 狀態 done），`/todo` 只剩 \#1「撤銷舊 OpenClaw 的金鑰」（真實提醒保持未完成）；稽核顯示 `slash:todo` 不經 LLM、0.74 s。Justin 回報輸入 `/` 時選單裡沒看到 todo：已用 Discord API 唯讀確認伺服端已註冊 `todo`、`reports`（共 79 個指令，15:32 sync 新增 2 個），是客戶端指令選單快取，重開 Discord 或 Ctrl+R 即可 |
| S7 | 通過：YouTube 檔案已封存刪除；`test_policy` 389/0 失敗；`probe_bypass` 108 探測 auto 0；`preflight` PASS；兩個 gateway `oom` 0 |

## 防呆補充處理

1. **每月第一個週日**：Hermes 用 croniter，標準 OR 語意（實測 `7 11 1-7 * 0` 在 12/1–12/6 每天都會觸發），也沒有 nth-weekday 語法。改成每週日 11:07 觸發，`maint-data --gate` 在當月 8 日之後的 11:00–11:30 回傳 `{"wakeAgent": false}`（Hermes 不叫醒模型、不送訊息）；手動 `hermes cron run` 不在該時段就不受限，需要時也可 `touch agent_work/watch/force_maint` 強制放行。用模擬日期單元測試：12-13 11:07 略過、12-06 11:07 放行、12-13 15:00（手動）放行。  
2. **縮圖與備份讀取**：縮圖統一 JPEG、寬 ≤640；config-backup 的 OpenClaw 遮蔽設定只讀 `workstation_ops/m13/m13_5/evidence/openclaw_config_masked.json`（justin 可讀），不碰 agent 私有目錄，`/mnt/c/ai_tools/agent` 排除 `openclaw/`、`secrets/`。  
3. **S6**：用臨時測試待辦，真實提醒不動（見 S6）。

## 過程中失敗與修正

- 週偵察第一輪超過長度：訊息含大量 commit 連結（3796 字元）。改短連結、再收緊提示詞（尚未導入類不附連結），第三次 1336 字元。  
- monthly-maintenance 的 `hermes-safe-update --dry-run` 在 gateway cgroup 內被它自己的保護擋下（exit 2）→ maint-data 改用 `systemd-run --user --wait --pipe` 在 gateway 之外執行，並新增 `HSU_NO_SEND` 讓 dry-run 不另外發 Discord 訊息。  
- config-backup 第一次 rsync 因子目錄未建立失敗（也順便驗證了失敗路徑會寫狀態）。

## 已知限制

- **arXiv API（export.arxiv.org）從這台機器回 403**，改用官方 listing 頁（arxiv.org/list//pastweek）取標題，再抓摘要；與規格「arXiv API」不同。標題關鍵字比對，可能漏掉標題沒寫關鍵字的論文。  
- 近 30 天 ws-watch 警報次數統計自 2026-12-02 才開始累計（之前沒有警報紀錄檔）。  
- 排程重疊手動觸發可能出現 `fire claim ownership lost`，重跑即可；手動觸發會各送一則 DM，creative-trends 今晚 20:07 也會照排程再送一次。  
- 本機 Hunyuan3D 2.1／Part 只有沒有 git 資訊的程式碼副本，無法比版本；TRELLIS 等標「尚未導入」。  
- `~/.hermes/daily-ai-digest.json`、`arxiv-response.txt` 是舊摘要排程留下的小檔，未動（不在刪除範圍）。

## 還原

改動前備份 `~/.hermes.m13_6c_20261202_152252/`（config、SOUL、plugins、scripts、skills、systemd、舊腳本、jobs.json）；YouTube 檔案在 6TB 封存檔；config-backup：`systemctl --user disable --now config-backup.timer`。

## H3 對接點

- `h3-weekly` 是 DR-1 週報雛形（腳本統計＋模型標「推測」）。  
- `creative-weekly` 的素材清單（本週新增、大檔、引用判定）是 M14 ai-inbox 入庫的來源。  
- 單一窗口維持：所有排程報告都由 Hermes bot 私訊。