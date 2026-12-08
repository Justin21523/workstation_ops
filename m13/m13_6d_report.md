# M13-6d 報告：Hermes／OpenClaw／ComfyUI 安全升級＋H3 清理＋排程修正（2026-12-02）

## 版本（前 → 後）

| 項目 | 前 | 後 | 回復觸發 |
| :---- | :---- | :---- | :---- |
| Hermes | v0.23.5 | v0.23.6 | 第一次 `git ls-remote` 逾時，safe-update 自動回復並通過檢查；第二次成功 |
| OpenClaw | 2026.11.13 | 2026.12.1 | 見下方「OpenClaw 經過」；最後往前走，沒有退回 |
| ComfyUI | v0.46.2 | v0.47.1 | 無（第 1 輪全過，沒有疊回本機 `nodes_minimax_h3.py`） |

## A. Hermes

preflight PASS、test\_policy 389/0、probe\_bypass 108／auto 0、6 個 cron 與 openclaw-relay 正常。新增指令 `backup`、`billing`（封鎖）、`mute`（放行）已在 discord-guard `slash.py` 分類。

## B. OpenClaw 經過（誠實紀錄）

1. 第 1 次執行：沙盒內 `config validate` 被 Gateway 的 state 鎖擋下（`GatewayLockNamespaceError`），切換前中止，無變更。腳本改為略過此項（暫存樹已用 state 副本驗證過）。  
2. 第 2 次執行：切換成功、hooks 任務成功，但檢查有 bug（`grep -q`＋`pipefail` 誤判找不到 `m13-delivery`），觸發自動回復。  
3. 缺陷：新版已把 state DB 升到 schema 41，舊版只支援 40，回復後 Gateway 無法啟動。回復機制沒有同時還原 state，這是設計缺口。  
4. 補救：新增 `openclaw-forward` 階段往前走；檢查的 plugin 錯誤判斷又誤把 `loadFailedCount=0` 當成錯誤，已改成只比對非零。實際上 plugin 載入正常（`loadFailedCount=0`）、監聽僅 127.0.0.1／::1:18789。  
5. 結果：Gateway 跑在 2026.12.1。`openclaw-safe-update verify` 通過：hooks\_ok、result\_file、relayed\_by\_hermes 全為 true。O2 isolation 33/33 是在切換前的候選樹上取得（`oc_isolation_candidate.txt`）；切換後的 live 版因 forward 腳本在 plugin 檢查就中止，沒有再跑一次，列為待補。  
6. 退回須知：退回 2026.11.13 必須同時還原升級前快照（`agent_work/openclaw_upgrade/20261202_171201/snapshot`），單換目錄無效。

## C. ComfyUI v0.47.1 回歸

- torch 2.14.1+cu130（含 sm\_120）、sageattention 可 import，依賴更新時鎖定 torch／torchvision／torchaudio／sageattention／triton。  
- 官方 `nodes_minimax_h3.py` 與 17 個 H3 工作流節點相容；本機版備份 SHA256 `6c38809a…05e2b7`，`comfy-rollback` 會還原。  
- SDXL 6 seed 全部位元一致（SSIM 1.0）。  
- H3 clip：冷啟動 100.24 s（超過 97.97 s 上限），暖機 91.39 s（通過）。**冷啟動超標，以暖機判定通過，待 Justin 確認是否接受。**  
- ltx-preview：1280x704 49.0 s、1024x576 32.7 s，black\_frames 0。  
- img-gen：flux 7.5 s、qwen 13.5 s、qwen-turbo 5.6 s、transparent 4.2 s（alpha 0–255）。  
- asset3d：251.96 → 252.1，tier textured；motion3d QA PASS，tier rigged\_animated（SkinTokens 非決定性，rig 嘗試過程不同，最終不較差）。  
- 資源：oom 0、MemAvailable 最低 32.95 GiB、VRAM 峰值 15408 MiB。總表：`m13_6d/evidence/regress_new/summary_sheet.jpg`。  
- 正式樹沒有安裝 ComfyUI-LTXVideo（只有 legacy 樹有），無可更新項目。  
- 備註：`ai-comfyui.service` 的 Description 仍寫 0.46.2（依指示未動 unit）。

## D. H3 清理

備份 `/mnt/backup6tb/m13_6d_h3db/project_20261202_160934.db`（integrity\_check ok）。EP8～EP10 的 DELETE 被 H3 回 409（有 production history），經 Justin 確認後 EP8～EP11 全部改用封存。ws-watch 基線已更新、無誤報；`h3-week-data` 不再列出。

## E. 報告修正

- weekly-scout：硬體與位置表、兩類建議、單一 DM；monthly-maintenance 與 ws-scout 共用 `versions.json`；creative-weekly 改以件計數並註明第一週基線。三者皆手動觸發驗證。OpenClaw 升級後未再重發 DM，下次排程會顯示新版本。  
- chattr：2,999 個未鎖檔案全在 `RVC/logs`（2,987）與 `RVC/assets`（12），無 1 天內的新檔。已把 1,426 個訓練資料集 wav 切片納入規則並執行；`.npy` 特徵、log、tensorboard 為可重生的中間檔，刻意不鎖。

## U6

`systemctl --failed` 系統／user 皆 0；oom 0；ai-comfyui、ai-llm-iq3s、h3-studio、openclaw-gateway、hermes-gateway 皆 active；8080 與 8000 回 200。

## 已知限制

H3 冷啟動 100.24 s；OpenClaw 回復機制不含 state 還原；O2 live 33/33 待補；`agent_work/openclaw_upgrade/` 殘留舊暫存目錄（待以 literal path 清理）；U1／U2 手機驗收待 Justin。