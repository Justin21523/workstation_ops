# M17 P1-2／P1-3 報告（2026-12-12）

主力 CLI＝pi-local 1.5.2；opencode＝1.18.34（網頁實測）；opencode2 2.5.1 未測網頁。

## 1. Trace 觀察頁（P1-2）
- Sidecar 內建記憶體 ring buffer（50 session／64 MB），127.0.0.1:8083 單檔深色頁，SSE 即時；平常不寫硬碟，`ai-witness start/stop` 才切換落地到 `witness/traces/`（.gitignore，停止後鏡像 6TB）。
- 驗證：pi-local 跑 D4 t5，9 輪、8 次 tool call，SSE 延遲平均 5.7 ms；首事件延遲新舊皆約 2.6 ms（<0.1 s）；D1 回歸 iq3s 4/4。無退步，沒有回退。
- 限制：fast／q6 回歸未跑（不自行切引擎）；紅色失敗卡片只有單元測試；opencode1／pi-next 空跑 150 s 未送請求，UA 辨識只靠單元測試；`witness.md` 未改（同步會動到各 CLI 設定），行為改在 `ai-witness` 腳本。

## 2. 多媒體（P1-3）
- 視覺實測：iq3s 能正確讀出文字、顏色、形狀；fast／q6 未載入，只做靜態檢查（q6 啟動沒有 `--mmproj`）。
- `media_prepare`（另立 stdio MCP，非掛 gateway）：圖片縮圖＋EXIF（不能看圖才 OCR）、影片場景關鍵幀 ≤12＋CPU ASR、音訊轉文字、PDF 全頁文字＋前 10 頁圖；輸出 `.media/<名>_<sha8>/manifest.json`，目錄自帶 `.gitignore`。路徑限制在專案內（含 symlink 逃逸）。單元測試 6 項。
- opencode web 1.18.34：附件按鈕接受 png／jpeg／gif／webp、PDF、文字程式檔，**不接受影片、音訊**，所以另做 `media-drop` 上傳頁。官方文件與實測一致：自訂 provider 沒宣告 `modalities.input: image` 時，網頁顯示 "Image input unsupported"，模型根本收不到圖。`opencode-web` 用疊加設定補上，原 `opencode.json` 沒動。只綁 127.0.0.1，隨機密碼。
- 驗收（錄影＋trace）：上傳 UI 錯誤截圖與 17 秒口述錄影，agent 呼叫 media_prepare、修改 `shop/cart.py`，測試由 1 failed＋1 error 變 5 passed，gate PASS，測試檔未動。口述為合成語音（espeak-ng）；測試檔本身也含規格，所以「靠媒體才做得出來」無法單獨證明。第一次嘗試因我除錯殘留的 4097 服務占埠失敗，不計。
- 限制：PDF 走 media-drop，未用 opencode 附件按鈕實測 PDF；ASR 只用 CPU，沒有動 gpu-lease。

## 3. 壓縮工具查證
| 項目 | 結果 |
|---|---|
| RTK | github.com/rtk-ai/rtk，Apache-2.0，穩定版 v1.3.0（v2 寫的 v1.2.1 存在但已被取代）；npm／PyPI 的 `rtk` 是無關專案，不可誤裝 |
| Headroom | github.com/headroomlabs-ai/headroom，Apache-2.0，v0.46.0（12/9，與 v2 相符）；套件名 `headroom-ai`，PyPI 的 `headroom` 是無關專案 |
| Sleev | GitHub not found；npm `sleev` 1.8.18，授權非開源，需登入、把對話經其服務壓縮，不適用本機離線原則 |
- RTK／Headroom 確實存在，但**沒有實際執行**：常設原則規定陌生第三方程式走 OpenClaw 沙盒，而 openclaw-gateway 正等 Justin 的 sudo 啟動。這與「存在就實測」有落差，等 Justin 決定（見下）。
- 改測 pi-local 內建 compaction（3 題×3 次，iq3s，同引擎對照）：對照組 pass^3 3/3；門檻 ~6k、~1k 兩種設定**都 0 次觸發壓縮**（原因未查明），token 變化 −2.6%／−6.1% 屬雜訊，未達 ≥20%。**不採用。** 已知限制：bench 上下文僅 ~4–9k，遠低於預設觸發點（~115k）。

## 待 Justin 決定
1. 要不要讓 RTK／Headroom 實測：等 OpenClaw 啟動後走沙盒，或你明確授權在隔離 venv 內以 justin 身分跑。
2. 簽核 `witness_p12.md`。
