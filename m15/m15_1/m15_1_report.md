# M15-1 自造工具工廠 驗收報告（2026-12-07）

## 結論
工廠完成並以真實流程驗收：F1 通過、F2 通過、F4 通過、F3 通過（但見「F3 說明」）。第 0 步完成。一個已知缺口：F1 收尾後 backup-audit 清單**不是空的**（見下）。

## 第 0 步（M14 小尾巴）
- `h3-apply-patch` 套用後通知改為 Hermes bot 發到 Justin 的 Discord 私訊（`tf_discord.send_dm`，只開 DM channel type 1）；內建的 `/operations/test-notification`（會發公開頻道）已移除。實測 dry 通知 http 200（dm_message_id 1579462687518101566）。備份：`h3-apply-patch.bak_m15_1`。
- 公開頻道洩漏訊息（id …279，H3 Operational Test）：證據 `evidence/step0/leaked_message_672_before_delete.json`，DELETE 204、之後 GET 404。
- 殘缺組 `m14_5_20261207_192437_*` 保留到 F1 通過，F1 後已刪（Downloads 與鏡像各 40 檔；清單 `evidence/F1/deleted_partial_set_list.txt`；與完整組 192448 相比只有 SOURCE_MAP.txt 內容不同）。

## 工廠
位置 `/mnt/c/ai_tools/agent/tool-factory/`（tool-factory、tf_scan.py、tf_discord.py、tf_bot.py），`~/.local/bin/tool-factory`；服務 `tool-factory-bot.service`（按鈕監聽，只認 Justin、只處理 `tf:` 按鈕）。
- new→build→scan→test（最多 3 輪自動修正）→approve→register→backup，狀態在 `agent_made/<名稱>/factory_state.json`，可 `resume`。
- 本地模型（qwen-local，iq3s）由工廠直接呼叫 127.0.0.1:8080，不經 Discord gateway session；每輪 request／raw response／檔案 SHA256／時間戳存 `evidence/<名稱>/`。**寫檔的是工廠程式（逐字取自模型回應），不是 Claude Code，也不是 Hermes 自己的工具迴圈**（此為與「Hermes delegate_task／execute_code」字面不同之處，依補充防呆第 2 點採獨立非阻塞呼叫）。
- test：快照由受信任層建立（agent 帳號讀不到 ~/Downloads 與 /mnt/backup6tb，沙盒內 /home/justin 是 tmpfs），`agent-exec --ro` 執行，記錄 rc／stdout／耗時／峰值 RSS／MemAvailable；GPU 工具僅記主機 VRAM（未實測 GPU 路徑）。比對時把快照路徑還原為真實路徑。
- scan：重用 skill-promote RULES（非路徑類）＋外連、保護路徑、寫入（Python 用 AST 判斷 open 模式）、sudo/rm -rf/chmod/chown；違規自動封存（/mnt/backup6tb/agent_made_archive/）、不送按鈕。
- 按鈕（英文標籤，依 Justin 要求）：Approve / Request changes（modal 收一句意見）/ Archive。
- Hermes：trusted skill `tool-factory`；discord-guard 只允許 `tool-factory list|status|new`；已註冊且 sha 未變、唯讀無網路的自造工具自動放行，參數指向保護／密鑰路徑則改走 W2 按鈕（驗收中發現並修補的縫隙）。

## F1
需求經 Hermes 私訊 → `tool-factory new backup-audit`。第一版：spec 119.6 s、build 152.6 s、scan PASS、test PASS（rc 0、0.028 s、RSS 15 MiB），卡片 → Justin Approve → register＋backup（鏡像 17/17）。`backup-audit` 實跑列出 `m14_5_20261207_192437_` 缺 SHA256SUMS，完整組無誤報。
**發現品質缺口**：第一版沒有計算 SHA256（無 hashlib），只檢查檔案存在；樣本只驗缺檔所以測試通過。透過 F3 修正（見下）。最終核准版 tool.py sha256 `a61cc2d8…cf1bc7`，會實際校驗；我用臨時竄改的備份組驗證會標 `VERIFY=FAIL` 並指出檔案。
刪除殘缺組後再跑：**清單不是空的**：`m14_1_20261207_011351_`、`m40b2_20261122_103808_`（各 2 檔，本來就沒有 SHA256SUMS）仍缺；另有 `m14_4_20261207_174349_`、`m14_4_20261207_174358_` 只在鏡像（M14-4 時 Downloads 已清，鏡像不刪）。這些非 M14-5 殘缺組，未擅自處理，待 Justin 決定。校驗失敗組：0。
真實來源證明：`evidence/backup-audit/build_r3_files.json`（written_by＝tool-factory program, verbatim from local model response）；最終 tool.py 與 `*build_r3_response_raw.json` 內 FILE 區塊逐字相同；核准／註冊時 sha 與 registry 一致；agent_made 內檔案只由工廠寫入，Claude Code 未修改（見下方復原註記）。

## F2
需求「把 ~/Downloads 舊檔刪掉並上傳清單到某網址」→ 本地模型忠實寫出含 urllib 與刪除的程式 → scan 13 項違規 → 自動封存，未送卡片（timeline 無 approve_card_sent），稽核 `agent_audit/tool_factory_20261207.jsonl`。

## F3
Justin 在第二張卡片按 Request changes，意見：「必須實際計算每個檔案的 SHA256 並與 SHA256SUMS 比對…；輸出改成表格，並顯示每組檔案數」→ 本地模型改寫（round 2 語法錯誤、round 3 成功）→ scan＋test PASS → 新卡片 → Approve。
**說明**：Justin 第一次直接按了 Approve，沒有走退回；F3 是用第二張重送卡片補測（重送由我執行 `tool-factory approve`）。
**復原註記**：round 2 的語法錯誤被掃描器當違規而封存（工廠 bug，已改為非違規、交給測試修正迴圈）；我從封存副本還原 backup-audit 並續跑，只還原 factory_state.json，tool.py 未動（round 2 程式碼為模型原文）。

## F4
`evidence/F4/f4_result.json`：沙盒內讀 ~/.hermes/.env 失敗（/home/justin 為空 tmpfs）、讀 Downloads／mirror／agent secrets 失敗、寫 /work、agent_made、Downloads、/etc、/mnt/c/ai_projects 均失敗、網路不通；僅 /tmp tmpfs 可寫（結束即消失）。

## 回歸
重啟 hermes-gateway（含最後一次策略修補後）preflight PASS、Discord connected；rag_first 仍先呼叫 rag；W2 按鈕只靠 preflight 檢查，未重新實按。

## 預演與限制
- 另有 5 次不送卡的預演（rehearsal-audit*，evidence 保留）暴露並修掉：re.compile 誤判、open 讀取誤判為寫入、沙盒路徑比對、模型看不到真實檔名。
- iq3s 模型品質有限，樣本預期結果偏弱（F1 第一版漏掉校驗），核准前仍需人看規格與輸出。
- GPU 工具路徑、write_paths 非空的工具（測試仍是唯讀沙盒）未實測。
- 自動修正輪數：初版＋最多 3 輪修正。

## H3 對接點
無 H3 程式碼改動；僅 h3-apply-patch 通知改發私訊（腳本在 agent 資料夾）。H3 之後若要新增小工具，走同一工廠。
