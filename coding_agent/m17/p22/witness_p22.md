# M17 P2-2 見證單（Witness Sheet）

- **鏡像備份目錄（6TB）**：`/mnt/backup6tb/m17_witness_p22_20261212_223255/`（`sha256sum -c SHA256SUMS.txt` `2/2 OK`）
- **備註**：錄影檔受 `.gitignore` 排除，僅保留於工作站本機與 6TB 鏡像。

| 類別 | 檔案路徑 | 說明 | SHA256 | Justin 簽核 |
|---|---|---|---|---|
| 10 大 App 跨軟體實測錄影 | `coding_agent/m17/witness/p22_apps_1080p15_fmp4.mp4` | AMD iGPU `varenderD129h264enc`（`0000:7c:00.0`、`drm-engine-enc: 96530438 ns`、RTX 5080 encoder sessions=`0, 0`）編碼 1080p 15fps fMP4（`34.67s`、`24,742,368` bytes、`104` moof boxes、`decodable=true`）；含 Brave SVG 星號無字按鈕 Holo2-4B L3 定位點擊（`1.05s` 冷啟、`937.61ms` 推理、點擊後綠標驗證）、LibreOffice Calc `kf6`、Dolphin、Step 2/3 渲染畫面，以及 `Holo2-4B` 25 秒閒置退出後 5080 VRAM `283 → 5483 → 283 MiB` 100% 歸還 | `4432f04b537fdd683021839fedabb4ab62a8573ba9ac64badb6267ae5381c0e6` | |
| Kdenlive / MLT-7 iGPU VA-API 算圖輸出 | `/mnt/backup6tb/m17_witness_p22_20261212_223255/p22_kdenlive_rendered.mp4` | `melt 7.36.1` + `h264_vaapi`（`renderD129`）無頭算圖 1280×720 100 影格（`4.0s`、`25,722` bytes、`blackdetect=0`、`freezedetect=0`） | `7f4ca33942c9b6504daa915f92f61374e5f596fd8e67bc503534b696884161b8` | |
