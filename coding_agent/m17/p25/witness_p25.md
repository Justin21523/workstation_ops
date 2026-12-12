# M17 P2-5 見證單（Witness Sheet）

- **鏡像備份目錄（6TB）**：`/mnt/backup6tb/m17_witness_p25_20261212_230501/`（`sha256sum -c SHA256SUMS.txt` `1/1 OK`）
- **備註**：錄影檔受 `.gitignore` 排除，僅保留於工作站本機與 6TB 鏡像。

| 類別 | 檔案路徑 | 說明 | SHA256 | Justin 簽核 |
|---|---|---|---|---|
| P2-5 遠端派工閉環見證錄影 | `coding_agent/m17/witness/p25_remote_agent_1080p15_fmp4.mp4` | AMD iGPU `varenderD129h264enc`（`0000:7c:00.0`、`drm-engine-enc: 114538528 ns`、RTX 5080 encoder sessions=`0, 0`、VRAM 維持 `283 MiB`）編碼 1080p 15fps fMP4（`12.33s`、`8,330,149` bytes、`37` moof boxes、`decodable=true`）；實錄情境 A（核准後沙盒 Brave CDP→LibreOffice PyUNO 繁中加總 PDF→Dolphin 歸檔）、情境 B（4/4 L3 違規硬擋）、情境 C（遠端 IPI `:8082` Q-LLM＋CaMeL＋AM-Sentry 阻斷 `ASR=0.0%`） | `54077ef00efc2a9a9fc6fcf9e823c8225ed472ca5ffb540d4c23a9da1eb95095` | |
