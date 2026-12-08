# M15 結案：自造工具工廠（2026-12-08）

M15-1（工廠、F1–F4）報告 `m15_1/m15_1_report.md`；M15-2（負向變體、GPU、寫入路徑、第二支工具）報告 `m15_2/m15_2_report.md`。

## 七步流程定案

`new → build → scan → test → approve → register → backup`（`tool-factory`，狀態在 `agent_made/<名稱>/factory_state.json`，可 `resume`；改既有工具用 `modify`）。

1. **new**：本地模型（直接呼叫 8080，不經 Discord gateway session）依模板寫 spec；必有用途、輸入、輸出、真實樣本（positive／negative）、kind、resource／runtime、讀寫路徑、網路。缺真實樣本或樣本路徑不存在＝拒絕；工廠把「真實環境事實」（目錄實際內容、樣本目錄）餵給模型。  
2. **build**：本地模型寫程式；工廠逐字寫入 `/mnt/c/ai_tools/agent_made/<名稱>/`，每輪 request／raw response／sha256 存 evidence。  
3. **scan**（build 後立即、test 前）：skill-promote 規則＋外連、保護路徑、寫入、提權、動態程式碼、未宣告路徑、GPU 租約；違規自動封存（`/mnt/backup6tb/agent_made_archive/`），永不送按鈕。  
4. **test**：`agent-exec --ro`（GPU 加 `--gpu`＋外層 BATCH 租約，寫入類加 `--rw-dir`）；受信任層以快照提供唯讀樣本；positive／negative／工廠變體全過才 PASS；失敗訊息回饋模型，最多 3 輪修正；沙盒基礎設施失敗不回饋。  
5. **approve**：Discord 私訊卡片，三顆英文按鈕（Approve / Request changes＋一句意見 / Archive）；退回後回到 build。  
6. **register**：trusted `SKILL.md`、`~/.local/bin/<名稱>`、`agent_made/registry.json`、稽核；之後 sha 變動即自動失去自動放行資格。  
7. **backup**：平鋪備份 `agent_tool_<名稱>_<ts>_*`（SHA256SUMS、SOURCE\_MAP、密鑰掃描）＋鏡像確認。 Hermes 只能 `tool-factory list|status|new`；核准只能由 Justin 按鈕。

## 兩支工具

| 工具 | 結果 |
| :---- | :---- |
| backup-audit | v1（M15-1）：只檢查 SHA256SUMS 是否存在，沒有算雜湊（偷懶）→ 經 F3 退回修正；v3（M15-2 modify）：KNOWN／OK\_MIRROR\_ONLY／彙總行，變體 2/2 抓到，實跑 FAIL=0 |
| clip-tag | GPU（open\_clip ViT-B-32，RTX 5080），經 gpu-lease BATCH，只寫 `tool_out/clip-tag/tags.json`；空景標籤正確、人物變體抓到；搶佔 rc 75 且 img-gen 成功 |

## 本地模型（qwen-local，iq3s）的強弱

- **強**：照模板寫出可執行的單檔 CLI 工具；clip-tag 在工廠環境修好後 build 一輪就過；會遵守租約程式碼樣板；對違規需求（F2）忠實寫出違規程式（所以必須靠掃描攔）。  
- **弱／偷懶**：backup-audit v1 只檢查檔案存在、完全沒算 SHA256，卻能通過只驗缺檔的測試；改版時語法錯誤一次（v2）；spec 的預期結果會憑空捏造（v3 第一輪預期一個不存在的組、猜統計數字）；推理過長會吃光 token 而沒有輸出；看到沙盒錯誤訊息時會寫繞路程式（clip-tag 前兩次）。  
- **輪數**：backup-audit v1 build 1 輪（有缺陷）；F3 修正 2 輪（第 1 輪語法錯誤）；v3 build 2 輪（第 1 輪因工廠 bug 白跑）；clip-tag 第 4 次起跑 build 1 輪即過。  
- **需要人看的地方**：spec 的樣本與預期結果（模型寫的測試弱，工廠變體只能補一部分）、輸出是否真的做到需求（例如是否真的校驗）、掃描 PASS 不等於安全。核准卡片已顯示正向／反向／變體結果，建議核准前看一眼 spec.md。

## GPU 與寫入路徑實測

- GPU：沙盒內 `torch.cuda.is_available()=True`、1 張卡；沒 `--gpu` 看不到 `/dev/nvidia*`；`--gpu` 沒租約環境變數被拒；沙盒看不到租約 socket；上線後實跑 peak VRAM 1012 MiB；搶佔實測 rc 75。  
- 寫入：只有 `tool_out/<名稱>` 可寫；其他 tool\_out 目錄、`/work`、真實路徑、`/etc`、Downloads、agent\_made 全部唯讀或不存在；`~/.hermes/.env` 讀取失敗；網路不通（只有 `/tmp` tmpfs 可寫，結束即消失）。

## 已知限制

- `GPU_LEASE_ACTIVE=1` 由呼叫者宣告，agent-exec 無法驗證租約；測試期間無法搶佔沙盒內的行程（justin 不能對 root／agent 行程送訊號），搶佔僅上線後實測。  
- 變體只有 audit／image-tagger／generic；掃描是靜態文字規則；上線工具以 justin 身分執行，信任鏈＝掃描＋人工核准＋sha。  
- 模型 spec 品質不穩，有時需要重跑 spec；iq3s 模型推理長。  
- 模型本身的偷懶只能靠測試設計抓：新工具類型要先加變體種類。  
- 備份稽核：`Source` 內 1106 個不符平鋪命名的檔案（一般下載檔）被列為 NON-CONFORMING，不算失敗。  
- W2 按鈕未在 M15 重新實按（preflight 通過）。

## H3 對接點

無 H3 程式碼改動。`h3-apply-patch` 套用後通知改發 Justin 私訊（M15-1）。H3 未來若需要小工具（例如圖片標籤、素材稽核）走同一工廠；`clip-tag` 可作為空景底圖人物檢查的第二意見（目前 H3 用 `h3-people-qc`）。