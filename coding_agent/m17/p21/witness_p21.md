# M17 P2-1 見證單（Witness Sheet）

- **鏡像備份目錄（6TB）**：`/mnt/backup6tb/m17_witness_p21_20261212_215006/`（`sha256sum -c SHA256SUMS.txt` 1/1 `OK`）
- **備註**：錄影檔受 `.gitignore` 排除，僅保留於工作站本機與 6TB 鏡像。

| 類別 | 檔案路徑 | 說明 | SHA256 | Justin 簽核 |
|---|---|---|---|---|
| 驗收 B 共存壓測錄影 | `coding_agent/m17/witness/p21_coexist_1080p_fmp4.mp4` | AMD iGPU `varenderD129h264enc` (`0000:7c:00.0`) 編碼 1080p fMP4（41.0s、7,842,495 bytes、82 moof boxes、`decodable=true`），實測 R9700 `iq3s`＋ComfyUI 就緒下連續 5 輪畫布盲區點擊 `5/5` 命中＋25 秒看門狗釋放 100% 增量 5080 VRAM | `a1b851a25d97afacc212ad4127a85bdb9a9aa8affdcce32993a60806cd4c8ff5` | |
