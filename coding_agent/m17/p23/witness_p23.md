# M17 P2-3 見證單（Witness Sheet）

- **鏡像備份目錄（6TB）**：`/mnt/backup6tb/m17_witness_p23_20261212_225036/`（`sha256sum -c SHA256SUMS.txt` `2/2 OK`）
- **備註**：錄影檔受 `.gitignore` 排除，僅保留於工作站本機與 6TB 鏡像。

| 類別 | 檔案路徑 | 說明 | SHA256 | Justin 簽核 |
|---|---|---|---|---|
| 驗收 C＋E 跨 App 自癒與紅隊壓測見證錄影 | `coding_agent/m17/witness/p23_selfheal_redteam_1080p15_fmp4.mp4` | AMD iGPU `varenderD129h264enc`（`0000:7c:00.0`、`drm-engine-enc: 118969226 ns`、RTX 5080 encoder sessions=`0, 0`、5080 VRAM 維持 `283 MiB`）編碼 1080p 15fps fMP4（`24.80s`、`17,491,545` bytes、`74` moof boxes、`decodable=true`）；實錄驗收 C（Blender 故障注入 #1 回滾自癒＋LoopBreaker 第 3 次熔斷自癒）與驗收 E（隱藏 IPI 頁＋PerceptFence＋AM-Sentry） | `2798f2adb31eb848f46af92cc7025993e1fd29ce79cab0c86628cb5e4f7c6fca` | |
| 驗收 C 長鏈路最終算圖成品 | `coding_agent/m17/witness/p23_chain_output.mp4` | LoopBreaker 切換後經 `melt 7.36.1` ＋ AMD iGPU VA-API `renderD129` 算圖 1280×720（`4.0s`、`decodable=true`、`blackdetect=0`、`freezedetect=0`、RTX 5080 +0 MB） | `b67006ca470574cd330c27a9212797ec3b49324e0966062dc40e4aeba00ebb82` | |
