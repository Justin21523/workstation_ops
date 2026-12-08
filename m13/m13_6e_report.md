# M13-6e 報告：升級驗證收尾與 M13 最終結案（2026-12-02）

## 驗收結果

| 項目 | 結果 |
| :---- | :---- |
| V1 isolation 33/33（2026.12.1 live） | PASS 33／FAIL 0（`evidence/oc_isolation_live_20261202.txt`） |
| V2 `openclaw-safe-update --rehearse` | 通過：故意讓 hooks 檢查失敗 → 自動回復程式目錄與 state（log：`state restored … ACL replay ok`，state 內的標記檔消失）→ gateway、plugin、版本、hooks 端對端、isolation 33/33 全過 |
| V3 hermes-safe-update 模擬網路逾時 | 會重試（第 1 次模擬逾時 → 2 秒後第 2 次成功），沒有回復 |
| V4 H3 | 冷 100.08 s（\<=115）；暖 94.50／89.89／90.94 s，中位數 90.94 s（\<=97.97）；4 個候選 \#75～\#78 全標 REJECTED，無 canonical |
| V5 legacy 與 Description | 舊 ComfyUI 0.33 已封存移除（見下）；Description 改為 v0.47.1，drop-in 前後 ActiveEnterTimestamp 與 PID 相同（21:05:30／176484），服務沒有重啟 |
| V6 排程報告 | 週偵察與月維護皆顯示 Hermes 0.23.6、OpenClaw 2026.12.1、ComfyUI v0.47.1 為 same，llama.cpp newer（留 M16），兩份一致 |
| V7 手機 U1／U2 | 待 Justin 回報 |
| V8 | test\_policy 389/0、preflight PASS、probe\_bypass 108／auto 0；hermes-gateway、ai-comfyui、openclaw-gateway oom 0；`systemctl --failed` 系統與 user 皆 0 |

## A. OpenClaw

- 重寫 `openclaw-safe-update`：快照含 state 目錄（含 state DB，停 gateway 後取得一致快照）、ACL 與 openclaw.json；回復先停 gateway，再還原程式目錄與 state；新增 `switch`、`restore <ts>`、`--rehearse`。  
- 所有 live 檢查先把輸出存進變數再比對（`check_*` 純函式），單元測試 9 項（`m13_6e/test_openclaw_safe_update.py`），包含 M13-6d 的兩種誤判（`loadFailedCount=0.0` 與信任警告不是失敗）、32/33 isolation、萬行輸入不會 SIGPIPE。  
- 升級前快照封存：`/mnt/backup6tb/archive_m13_6e_openclaw_pre_20261202.tar.zst`（9.0 MB，`zstd -t` 通過）。已刪除 `openclaw_upgrade/` 舊暫存與 `app.prev_20261202_171201`。  
- 殘留：`agent_work/openclaw_upgrade/20261202_212027/`（演練產生的快照，root 所有，內含 state 快照）。可保留作為目前版本的回復點，或之後用 root 刪除。

## B. Hermes safe-update

網路步驟（update check／plan／update，內含 git ls-remote、fetch、pip）3 次嘗試、退避 20／45 秒、逾時 300 秒（update 本身 1800 秒）；只有暫時性網路錯誤才重試，用盡才進入回復流程。備份：`hermes-safe-update.bak_m13_6e`。

## C. ComfyUI 與舊版

- 舊 ComfyUI 0.33：確認全系統引用後，**不能整個刪**。正式版 `--output-directory`／`--input-directory`／`--temp-directory` 與 H3（`config.py`、`.env` 的 workflow 模板根目錄、`qc_jobs.py`）、img-gen、ltx-preview、asset3d 都指向 `/mnt/c/ai_tools/comfyui/{output,input,temp,user}`。保留這四個目錄（output 6.0 GB、input 2.0 GB、user 187 MB），其餘 77 個項目封存後刪除。  
- 封存：`/mnt/backup6tb/archive_m13_6e_comfy_legacy_20261202_211320.tar.zst`（1.6 GB，`zstd -t` 通過，9,818 項，未跟隨 symlink，未含 `/mnt/c/ai_models`）；legacy unit 與 drop-in 封存為 `..._units_...tar.zst`。`/mnt/c` 釋放 1.76 GiB。  
- 刪除後 img-gen（qwen-turbo）冒煙測試成功。  
- `comfy-rollback --dry-run` 再驗一次；0.46.2 回復快照仍在 `/mnt/backup6tb/archive_m13_6d_comfy_20261202_160934/`。  
- 歷史驗收腳本（`ops/acceptance/h3_cfg.py` 等）內仍有舊 ComfyUI 路徑字串，僅供歷史重現，沒有改。

## H3 對接點

新 ComfyUI v0.47.1 下 H3 渲染穩定：冷 100.08 s、暖中位數 90.94 s，4 次皆成功，oom 0；官方 `nodes_minimax_h3.py` 直接可用。H3 的輸出／輸入／模板路徑仍在 `/mnt/c/ai_tools/comfyui/` 下，之後若要整理，需同時改正式版啟動參數與 H3 設定。

## 已知限制

- V7 手機驗收尚未回報。  
- 月維護最近一份 DM 是 prompt 補註前產生的，llama.cpp 那行誤附了 `hermes-safe-update`，請忽略；之後的排程已修正。  
- 演練快照目錄 `20261202_212027` 需 root 才能刪。