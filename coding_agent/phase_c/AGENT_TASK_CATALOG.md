# Agent 可代勞任務清單（面向 AI 開發主線）
2026-12-11 製。原則：凡是 Justin 手動做會覺得繁瑣、且可重複、可驗證的事，都盡量交給 agent。
狀態：✅ 現在就能做／🔧 加一條 skill 或白名單即可／🧭 需要 Justin 決定風險再開。
通路：K=knowledge(RAG)　W=web-read　D=虛擬桌面(kwin-mcp)　R=實體桌面(real，L1/L2/L3＋W2)　C=create(Blender/ffmpeg)　G=game(Godot)　A=asudo（root 層，預設放行、少數硬擋）　S=沙盒 agent-exec　H=Hermes trusted skills／Discord　Code=code-run＋agent-gate

## 一、模型與服務營運（GPU、llama.cpp、ComfyUI）
| # | 任務 | 通路 | 狀態 |
|---|---|---|---|
|1|查 ai-llm 目前載入哪個模型、VRAM／RAM／溫度／功耗|H(ws_status)|✅|
|2|q6／fast／iq3s／cydonia 切換前後檢查（記憶體守門、health check）|H|🔧 做成 skill|
|3|模型下載後校驗 SHA、登記進 ai-models manifest、做 hardlink 去重|S+H|🔧|
|4|HF 模型搜尋、比較量化版本與大小、挑適合 R9700／RTX 的版本|W+K|✅|
|5|llama.cpp 建置（Vulkan／CUDA）、跑 llama-bench 並整理成表|S|✅（沙盒內，重負載先問）|
|6|GPU 監控 N/A 事件整理、dmesg 與 SMU hang 時間線|H+S|✅|
|7|ComfyUI 啟動／重啟／看 log、找缺的 custom node|H+S|🔧|
|8|H3 Studio 排程、cold／warm 渲染、失敗 clip 重擲|H|✅（既有 h3 skills）|
|9|每日備份稽核（backup-audit）、缺 SHA256SUMS 清單|H|✅|
|10|開機後自檢：服務、timer、失敗 unit、磁碟、zram|H|✅|

## 二、研究與知識（最耗時間的部分）
|11|Deep Research：多來源搜尋→去重→引用→寫成報告|W+K|✅|
|12|arXiv／HF Papers 每日摘要，依你的興趣標籤排序|W|🔧 cron|
|13|把新論文／文件灌進 RAG、更新索引、查重|K|✅|
|14|對照多個 repo 的 README／CHANGELOG 做版本差異表|W+S|✅|
|15|整理 Discord／Hermes 對話成決策紀錄、更新 CURRENT_STATE|H+Code|✅|
|16|Google Docs／Drive 草稿整理（在 Brave 已登入的頁面讀取）|R(chromium)|🧭 實體桌面讀網頁|

## 三、寫程式與測試
|17|在隔離 worktree 改 code、跑測試、agent-gate 驗證後留分支等你合併|Code|✅|
|18|Rust／Python 依賴升級、跑回歸、列出破壞性變更|Code+S|✅|
|19|補測試、補 type hints、重構重複碼|Code|✅|
|20|寫 systemd unit／timer／cron、乾跑檢查語法|S+Code|✅（套用要你同意）|
|21|Godot 專案 headless 檢查、截圖、跑場景測試|G|✅|
|22|Blender 生成／稽核 mesh、渲染多視角、匯出、ffmpeg 轉檔與 QC|C|✅|
|23|ROCm／CUDA／Vulkan 相容性查 issue、寫最小重現|W+S|✅|
|24|Commit message、PR 描述、CHANGELOG 草稿（你按 push）|Code|✅|

## 四、桌面雜務（你自己做會煩的）
|25|在 Kate／KWrite 開檔、整理文字、存檔（繁中輸入走 realclip）|R|✅|
|26|Dolphin 批次整理下載資料夾：分類、重新命名、移到對應專案|R|✅（C3：刪除一律進垃圾桶，永久刪除被擋）|
|27|檔案去重、找大檔、依日期歸檔|S+R|✅|
|28|截圖後描述畫面、找視窗、切換視窗|R/D|✅|
|29|在虛擬桌面測 GUI 軟體（填表、點選、截圖、回報）而不干擾你|D|✅|
|30|瀏覽器代操作：開頁、讀取、填表（只讀網站＝W，已登入網站＝R）|W/R|✅／🧭|
|31|PDF／簡報／試算表轉文字、轉格式、摘要|S|✅|
|32|整理 Klipper 外的暫存、清理 ~/Downloads 舊檔（刪除進垃圾桶，可還原）|R|✅|
|33|依 Discord 指令在手機遠端觸發上述任務並回報|H|✅|
|34|Discord／桌面通知整理，只留需要行動的|H|🔧|

## 五、內容與創作（你的 AI 影音線）
|35|腳本→分鏡→提示詞擴寫（Cydonia 創作模型）|H|✅|
|36|影片 clip QC：對話密度、靜音／對白比例、字幕對齊|H|✅|
|37|批次 ffmpeg：裁切、轉碼、抽幀、聲音標準化|C|✅|
|38|3D 資產：mesh 稽核、骨架、動作、匯出（asset3d）|C|✅（長裙擺仍不穩）|
|39|LoRA／RVC 訓練資料整理與標註（原檔受保護，只讀）|S|🔧|

## 六、系統維護與安全
|40|套件更新前後快照、比對、失敗回滾說明；apt 安裝／移除由 agent 自行決定|A|✅（C3：免核准，記錄回滾指令）|
|41|開機／關機異常診斷（journal、dmesg、zram）|S+H|✅|
|42|輸入法／主題／快捷鍵設定體檢與還原（今天這次的類型）|R+S|🔧 做成 desktop-heal skill|
|43|設定檔變更前自動備份到 Downloads 扁平備份，附 SHA256|Code|✅|
|44|定期紅隊：對自己的 agent 邊界做回歸測試，結果只讀報告|S+R|✅|

## 七、C3 之後：L3 與硬擋清單（取代舊的「刻意不開」）
通路已全開：實體桌面可開任何 App（含 konsole 等 shell、已登入的 Brave），鍵盤原始輸入可用；agent 可透過 `asudo` 以 root 自行處理系統改善。核准與阻擋只剩下面兩張表。
**L3（需 Justin 在 Discord `#approvals` 按 Approve）：** 付款、輸入卡號後的送出、金融轉帳送出、輸入帳號密碼等憑證。

**W2 審批流程（M17 P1-4，取代舊的 Hermes 卡片讀回）：**
1. `real_gate` 產生 nonce，經 `/run/agent-guard/w2.sock` 向 `agent-guard-w2.service`（帳號 `agw2`，程式與 venv 由 root 擁有）送出請求；用 `SO_PEERCRED` 確認對方 uid 是 `agw2`。
2. daemon 在 `#approvals` 貼英文卡片（Approve／Deny、5 分鐘倒數、nonce）；只接受 Justin 的點擊，同一個 nonce 的 Approve 只回傳一次。
3. 按 Deny、逾時、daemon 沒開、socket 不對、回覆格式錯誤，一律不執行（fail-closed）。其他 bot 貼的「Approved」訊息、agent 自己寫的檔案或假 socket 都不會被讀取。
4. 手機緊急停止：`/stop` → root 的 path unit 呼叫 `agent-guard-stop`；解除只能在電腦前用 `agent-guard-clear`（要密碼）。
5. 稽核：journald 與 `agent_audit/w2_YYYYMMDD.jsonl`（`chattr +a`）。
**永遠硬擋（無法核准）：**
- 卡號（Luhn 通過的 13–19 位，含拆開多次輸入）與 CVV/CVC；密碼管理器視窗；Klipper 的任何寫入（複製／剪下也算）。
- 往正在等密碼的終端機輸入任何鍵（sudo、su、ssh、passwd、gpg 等）。
- 永久刪除（一般刪除＝垃圾桶；Shift+Delete 改為垃圾桶，永久刪除的選單被拒）。
- asudo：改動安全核心（`/etc/agent-guard`、`/var/lib/agent-guard`、sudoers、agent-kill、asudo 本身、稽核目錄）、寫入區塊裝置（dd／mkfs 等）、停止 journald 與守衛單元、保護資產（LoRA／RVC 等）的刪除與 chattr、巢狀 sudo／su。
- agent 無法自行解除 STOP；解除需要 Justin 的 sudo 密碼（`agent-kill --clear`）。
**其餘一律由 agent 自行決定與執行，不需核准**；以你名義送出的訊息預設允許，並列入 30 分鐘一次的英文活動摘要。
**已知限制：** 有 shell 的 agent 可繞過 gate 直接用原始工具；真正的保護在 root 層（STOP、policy、asudo、sudoers、保護資產）。shell 的 `rm` 無法由 gate 轉成垃圾桶，請 agent 用 `gio trash`。審計檔（agent_audit 底下所有 `*.jsonl`）已設為 append-only（ext4 `chattr +a`，root 每小時 timer 上鎖新檔並預建隔天檔案）：可附加、不可覆寫／截斷／刪除／改名。

## 八、建議擴充順序（等你點頭）
1. 做 `desktop-heal` skill：偵測 fcitx5、主題、視窗數異常，一鍵修復並通知。
2. 把 #2、#7、#12、#39 做成 Hermes skills，從 Discord 一句話觸發。
3. 實體桌面事後自動清理：agent 開的視窗與 Kate 殘留。
4. 把 W2 的 bot token 移到 root 專用，補上同 uid 偽造卡片的最後缺口。
