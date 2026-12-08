# M13-4c 驗收報告：Slash 指令與快捷指令、img-gen、網頁操作、遺留問題（2026-12-01）

## 結論

**verified，附已知限制。** E1～E8 通過（E3 分兩次傳完；E6 圖片正確，但模型另外編了一段假的完成通知）。E9 第 1 輪未過（手機找不到 `/h3-status`），第 2 輪通過；之後依你的要求把回覆改成公開。H3 修正第 1 次套用失敗（我的工具寫錯），第 2 次成功。

## A. Slash 指令

- 啟用 `slash_commands`；`allow_admin_from`、`group_allow_admin_from` 設為你的 ID。Discord 同步 77 個全域指令（含 `/skill`）。  
- v0.23.5 **沒有原生封鎖清單**（只有管理者／一般使用者），因此在 `discord-guard` 的 `pre_gateway_dispatch` 攔截。封鎖指令仍會出現在選單，執行時被拒。升級後出現的新指令在分類前一律拒絕。  
- 快捷指令：`/ws`、`/h3`、`/jobs`、`/cancel <job_id>`、`/model <profile>`（同 `/llm`）。用 plugin 註冊：原生 `quick_commands` 不會出現在 Discord 選單、不能帶參數。不經過 LLM，忙碌中也能用；本機測得 0～0.5 秒，手機實測處理 0.9～1.9 秒。原本的模型下拉選單不再出現。  
- OpenClaw bot 的 49 個全域指令已清除（清單：`agent_work/discord_commands_before_m13_4c.json`）；OpenClaw 服務全部 inactive、停用，crontab 項目都已註解。  
- H3 衝突：H3 註冊的是伺服器（guild）指令，Hermes 只同步全域指令，不會覆蓋。H3 bot 原本會回應任何斜線指令 → 已修（見 D3）。Hermes 收到 `h3-` 指令時只在 log 記 `CommandNotFound`，不回應。

### 分類表（105 個原生指令；封鎖 23 個）

| 指令 | 用途 | 分類 |
| :---- | :---- | :---- |
| `/start` | 回應平台啟動訊號 | 開放 |
| `/new` | 開新對話 | 開放 |
| `/topic` | Telegram 私訊主題 | 開放 |
| `/clear` | 清畫面並開新對話 | 開放（CLI 專用，Discord 選單沒有） |
| `/redraw` | 重畫終端畫面 | 開放（CLI 專用，Discord 選單沒有） |
| `/history` | 顯示對話紀錄 | 開放（CLI 專用，Discord 選單沒有） |
| `/save` | 匯出目前對話 | 開放 |
| `/retry` | 重送上一則訊息 | 開放 |
| `/prompt` | 用編輯器撰寫下一則訊息 | 開放（CLI 專用，Discord 選單沒有） |
| `/undo` | 退回幾輪對話 | 開放 |
| `/rewind` | 回到較早的提問重編 | 開放（CLI 專用，Discord 選單沒有） |
| `/title` | 設定對話標題 | 開放 |
| `/handoff` | 把對話交給訊息平台 | 開放（CLI 專用，Discord 選單沒有） |
| `/branch` | 分支出新對話 | 開放 |
| `/worktree` | 管理 git worktree | 開放（CLI 專用，Discord 選單沒有） |
| `/compress` | 壓縮對話內容 | 開放 |
| `/rollback` | 列出或還原檔案檢查點 | 封鎖：直接還原檔案，不經過權限分級 |
| `/snapshot` | 建立或還原設定快照 | 封鎖：還原 Hermes 設定（CLI 專用，Discord 選單沒有） |
| `/export` | 匯出 profile | 封鎖：匯出整個 profile（含設定）（CLI 專用，Discord 選單沒有） |
| `/import` | 匯入 profile | 封鎖：匯入外部 profile（CLI 專用，Discord 選單沒有） |
| `/stop` | 停止背景程序 | 開放 |
| `/discard` | 丟棄重啟時中斷的回合 | 開放 |
| `/pause` | 全域暫停新工作 | 開放 |
| `/approve` | 核准待審指令 | 開放 |
| `/deny` | 拒絕待審指令 | 開放 |
| `/bg` | 在另一個背景對話執行 | 開放 |
| `/btw` | 旁支提問 | 開放 |
| `/agents` | 顯示進行中的代理與工作 | 開放 |
| `/journey` | 學習歷程時間軸 | 開放（CLI 專用，Discord 選單沒有） |
| `/queue` | 排下一回合的訊息 | 開放 |
| `/steer` | 在下個工具呼叫後插話 | 開放 |
| `/goal` | 設定持續目標 | 開放 |
| `/heartbeat` | 閒置時定期重新提問 | 開放 |
| `/refine` | 立即把教訓寫進記憶與 skill | 封鎖：直接改寫記憶與 skill |
| `/review` | 派子代理審查剛才的工作 | 開放 |
| `/loop` | 定期重跑一段提示 | 開放 |
| `/plan` | 只寫計畫不執行 | 開放 |
| `/moa` | 多模型混合跑一次 | 開放 |
| `/subgoal` | 為目標加條件 | 開放 |
| `/status` | 顯示對話與模型資訊 | 開放 |
| `/egress` | Docker 對外代理狀態 | 開放 |
| `/context` | 顯示上下文用量 | 開放 |
| `/whoami` | 顯示你的指令權限 | 開放 |
| `/profile` | 顯示目前 profile | 開放 |
| `/sethome` | 把此聊天設為通知主頻道 | 封鎖：會改通知送達的位置 |
| `/resume` | 恢復具名對話 | 開放 |
| `/sessions` | 瀏覽舊對話 | 開放 |
| `/config` | 顯示設定 | 封鎖：修改設定（CLI 專用，Discord 選單沒有） |
| `/model` | 切換模型 | 開放（改由 `/model <profile>` 快捷處理） |
| `/codex-runtime` | 切換 Codex 執行環境 | 封鎖：切到另一個執行環境，指令不經過本機權限分級 |
| `/personality` | 設定人格 | 開放 |
| `/statusbar` | 狀態列開關 | 開放（CLI 專用，Discord 選單沒有） |
| `/battery` | 電量顯示開關 | 開放（CLI 專用，Discord 選單沒有） |
| `/timestamps` | 時間戳開關 | 開放（CLI 專用，Discord 選單沒有） |
| `/diff` | 顯示 git 變更 | 開放 |
| `/verbose` | 工具進度顯示程度 | 開放 |
| `/focus` | 只看提問與最終回覆 | 開放（CLI 專用，Discord 選單沒有） |
| `/footer` | 回覆頁尾資訊開關 | 開放 |
| `/yolo` | 略過所有危險指令核准 | 封鎖：會略過所有核准 |
| `/approvals` | 設定核准模式 | 封鎖：會修改核准模式 |
| `/reasoning` | 推理強度與顯示 | 開放 |
| `/fast` | 快速模式 | 開放 |
| `/skin` | 介面主題 | 開放（CLI 專用，Discord 選單沒有） |
| `/indicator` | 忙碌指示樣式 | 開放（CLI 專用，Discord 選單沒有） |
| `/voice` | 語音模式 | 開放 |
| `/wake` | 喚醒詞 | 開放（CLI 專用，Discord 選單沒有） |
| `/busy` | 忙碌時訊息處理方式 | 開放 |
| `/autoprune` | 自動清除舊對話 | 開放 |
| `/tools` | 開關工具 | 封鎖：開關工具（CLI 專用，Discord 選單沒有） |
| `/toolsets` | 列出工具組 | 封鎖：開關工具組（CLI 專用，Discord 選單沒有） |
| `/skills` | 搜尋與安裝 skill | 封鎖：可安裝外部程式碼 |
| `/memory` | 審查記憶寫入 | 開放（`approval` 子指令封鎖） |
| `/bundles` | 列出 skill 組合 | 開放 |
| `/pet` | 終端寵物 | 開放（CLI 專用，Discord 選單沒有） |
| `/hatch` | 產生寵物 | 開放（CLI 專用，Discord 選單沒有） |
| `/learn` | 從描述學成 skill | 開放 |
| `/init` | 產生 AGENTS.md | 開放 |
| `/cron` | 管理排程 | 封鎖：管理排程請直接跟我說，我會用按鈕向你確認（CLI 專用，Discord 選單沒有） |
| `/suggestions` | 自動化建議 | 開放 |
| `/blueprint` | 用範本建立自動化 | 開放 |
| `/curator` | 背景整理 skill | 封鎖：背景改寫 skill，不經過權限分級 |
| `/kanban` | 多代理看板 | 封鎖：派出的工作者程序是否受權限分級，沒有驗證過 |
| `/reload` | 重新載入 .env | 封鎖：重新載入環境變數與密鑰（CLI 專用，Discord 選單沒有） |
| `/reload-mcp` | 重新載入 MCP | 開放 |
| `/reload-skills` | 重新掃描 skill | 開放 |
| `/browser` | 接上你的瀏覽器 | 封鎖：接上你本人的瀏覽器（CLI 專用，Discord 選單沒有） |
| `/plugins` | 管理 plugin | 封鎖：管理 plugin（權限機制本身）（CLI 專用，Discord 選單沒有） |
| `/commands` | 分頁列出指令 | 開放 |
| `/help` | 說明 | 開放 |
| `/palette` | 指令面板 | 開放（CLI 專用，Discord 選單沒有） |
| `/restart` | 重啟 gateway | 開放 |
| `/usage` | token 用量 | 開放 |
| `/subscription` | 訂閱方案 | 封鎖：付費帳號操作（CLI 專用，Discord 選單沒有） |
| `/login` | 帳號登入 | 封鎖：帳號登入 |
| `/topup` | 帳號餘額 | 封鎖：付費帳號操作 |
| `/insights` | 使用分析 | 開放 |
| `/platforms` | 平台狀態 | 開放（CLI 專用，Discord 選單沒有） |
| `/platform` | 暫停或恢復訊息平台 | 開放 |
| `/copy` | 複製回覆 | 開放（CLI 專用，Discord 選單沒有） |
| `/paste` | 貼上圖片 | 開放（CLI 專用，Discord 選單沒有） |
| `/image` | 附加本機圖片 | 開放（CLI 專用，Discord 選單沒有） |
| `/update` | 升級 Hermes | 封鎖：升級要用 hermes-safe-update（在你自己的終端機執行） |
| `/version` | 版本 | 開放 |
| `/debug` | 除錯報告 | 開放（`upload` 封鎖） |
| `/quit` | 離開 CLI | 開放（CLI 專用，Discord 選單沒有） |

另外：`queue`、`steer`、`bg`、`loop` 等「帶文字稍後執行」的指令，內含被封鎖指令時一併拒絕。

## B. img-gen

`/mnt/c/ai_tools/media/img-gen/img_gen.py`（`~/.local/bin/img-gen`）。skill `img-gen`（也可用 `/skill` 呼叫）；`images/` 為只增不改區。 安全：MemAvailable \< 12 GiB 拒絕、ComfyUI 無回應報錯、低於 8 GiB 中斷自己的工作、不碰 unit。

| 引擎 | 耗時（s） | VRAM 峰值（MiB） | 結果 |
| :---- | :---- | :---- | :---- |
| flux | 7.3 | 10394 | RGB |
| qwen（中文海報） | 13.2 | 13530 | RGB，標題「海邊的夏天」目視正確 |
| qwen-turbo | 8.1 | 13538 | RGB |
| qwen `--transparent` | 12.2 | 13578 | RGBA，92.3% 像素透明 |

1024x1024、seed 424242、各 1 次；只實測過約 100 萬畫素。Qwen-Image-2.1 為非商用元件。SDXL 回歸 seed 424242 像素一致。

## C. 網頁操作

- `pw-mcp-gated` 以 MCP server `pw` 掛進 Discord（25 個工具），瀏覽器在 `agent` 沙盒。  
- 規則集中在 `pw_gate.py`，guard 與 proxy 共用。按鈕核准後 guard 寫一次性放行檔（120 秒、只放行同一個呼叫），proxy 不會二次攔截。  
- 自動：開網頁、讀取、點連結與一般按鈕、cookie 同意／拒絕、截圖、填一般欄位。  
- 按鈕（顯示網址與動作）：送出表單、登入、填個資、下單付款、刪除類按鈕、上傳、執行會改變頁面的程式、接受對話框。  
- 實測：真實鏈路 14／14（含沒有放行檔時 proxy 拒絕）。  
- `ltx-preview --size 1024x576`：5 秒片 exec 42.3 s、121 幀、含音訊。

## D. 遺留問題

- **清理**：先搬到 `agent_work/.trash/<日期>/`，7 天後刪除，超過 20 GB 先刪最舊。dry-run 與實跑通過。上次誤刪的 121 個檔案**沒有還原**：107 個對應的輸出資料夾仍在，14 個對不到來源。  
- **chattr-new-assets**：每天 04:45；首跑檢查 12030 檔、鎖 0 個、錯誤 0。尚未實際遇到新檔案。  
- **H3**（沒有可停用 `desktop` 的設定，改程式）：  
  - `m13_4c`：派送前把 `desktop` 列標 `SKIPPED`；bot 只回應 `h3-` 指令。測試通知後 PENDING 的 `desktop` 列 0。  
  - `m13_4c_public`：`h3-` 指令回覆公開；`h3-audit` 維持私人。  
  - 兩次都經 Discord 按鈕核准。第 1 次套用失敗：工具用了需要密碼的 `sudo systemctl`，我沒有先實測；改成停止 H3 程序、由 systemd（`Restart=always`）拉起，不用 sudo。第 1 次失敗時檔案有自動還原，但訊息誤報服務沒恢復。  
  - 新測試修正前失敗、修正後通過；相關測試 65 過 1 敗（`test_discord_backend_status_endpoint`，修改前就失敗）。  
  - h3 repo 目前有**未 commit** 的修改（2 個原始檔、2 個測試檔）。還原順序：先 `m13_4c_public --undo`，再 `m13_4c --undo`。

## E. 手機驗收

| 題 | 結果與證據 |
| :---- | :---- |
| E1 | 通過：選單同步 77 個、舊指令 0；`/reset` 有紀錄 |
| E2 | 通過：三個指令不經 LLM，log 0.9～1.9 s |
| E3 | 通過：q6（20:58，23 s）與 iq3s（21:15）都用 `/model` |
| E4 | 通過：`/yolo` 拒絕 |
| E5 | 通過：無按鈕，2 張圖 18 s |
| E6 | 通過（有問題）：透明圖 98% 透明；**模型回覆裡編了不存在的工作 `20261218_045223_…` 的成功通知** |
| E7 | 通過：無按鈕、截圖送達；約 2.5 分鐘，lancedb.com 首頁數步各約 30 s |
| E8 | 通過：出按鈕、拒絕後未送出 |
| H3 套用 | 第 2 次成功 |
| E9 | 第 2 輪通過；公開回覆套用後你確認可見 |

假通知的處理：`SOUL.md` 禁止自己寫完成通知；輸出過濾會移除指向「沒有結果紀錄的工作」的通知（用原始回覆測過，真通知不受影響）。推測起因是系統通知會進對話紀錄、模型照樣模仿；只擋得住帶工作 id 的格式。

## 本機驗收

`test_policy.py` 341 例 0 失敗；繞過試探 108 個 0 個自動放行；preflight PASS；5 個主要服務 active；gateway `oom`／`oom_kill` 0（峰值約 547 MiB）。結束時 failed 0／0；套用 H3 修正時 `h3-studio-healthcheck` 剛好撞到重啟空檔失敗一次，下一輪自行恢復。

## 已知限制

1. 按下核准就是很高的權限；分級靠指令解析與規則，不是沙盒。  
2. 網頁規則靠文字與表單結構判斷：沒有關鍵字、不在表單內的按鈕（例如只有圖示）按下去可能改變資料；開網址（GET）本身也可能觸發動作。  
3. 瀏覽器連不到本機服務與區網；截圖檔名要帶 `web/`；`agent_work/web/` 的 `.pw_session_*` 暫存資料夾不會全部自動清掉。  
4. 垃圾區在 `agent_work`，分身可以不經按鈕刪除其中檔案。  
5. 要改 LoRA／RVC：`root_m13_4c.sh undo`（停排程）與 `root_m13_4b.sh undo chattr` 兩個都要跑。  
6. Discord 會提示「No home channel」；`/sethome` 已封鎖，我沒有另外設定。  
7. 升級 Hermes 用 `hermes-safe-update`（仍只做過 dry-run）；DM 不引用沒有自動檢查。  
8. `agent-job cancel` 不會中斷已進 ComfyUI 佇列的工作。

## H3 對接點

- **DR-4 參考圖工廠**：基礎指令 `img-gen` verified；與 H3 串接 planned。  
- **DR-1 審核通知**：通知通道 verified（Discord `SENT`、`desktop` 不再堵塞、指令互不搶答）；實際審核按鈕流程**未測**。

## 常用指令

```sh
sudo bash /mnt/c/ai_projects/workstation_ops/m13/m13_4c/root_m13_4c.sh undo   # 停掉每日鎖檔並解鎖它鎖的檔
h3-apply-patch m13_4c_public --check
media-tmp-clean --dry-run
```

改動前備份：`~/.hermes.m13_4c_20261201_203548/`。